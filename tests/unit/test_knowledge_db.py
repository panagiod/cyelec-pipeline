"""Unit tests for CyElec's citation-verified Engineering Knowledge DB."""

from __future__ import annotations

from pathlib import Path

import pytest

from cyelec.knowledge import EngineeringKnowledgeDB, load_knowledge_db
from cyelec.models.building import RoomType


def test_knowledge_db_loads_and_covers_all_room_types() -> None:
    """Every canonical RoomType must have a complete, cited provision entry."""
    kb = load_knowledge_db()
    assert isinstance(kb, EngineeringKnowledgeDB)
    assert len(kb.references_catalog.references) >= 10
    for rt in RoomType:
        prov = kb.get_room_provision(rt)
        assert prov.target_lux >= 50
        assert prov.ref_ids, f"RoomType {rt.value} missing source citations"
        for rid in prov.ref_ids:
            assert rid in kb.references_by_id


def test_knowledge_db_respects_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    """load_knowledge_db() must honor CYELEC_STANDARDS_DIR for Docker/Cloud Run containers."""
    repo_standards = Path(__file__).resolve().parents[2] / "standards"
    monkeypatch.setenv("CYELEC_STANDARDS_DIR", str(repo_standards))
    load_knowledge_db.cache_clear()
    try:
        kb = load_knowledge_db()
        assert kb.references_catalog.db_version.startswith("CYELEC-KDB")
    finally:
        load_knowledge_db.cache_clear()


def test_knowledge_db_fts5_search() -> None:
    """SQLite FTS5 index must return relevant cited engineering rules."""
    kb = load_knowledge_db()
    em_hits = kb.search("BS 5266 emergency lighting exit")
    assert em_hits
    assert any("BS5266_EN1838_ABB" in h.ref_ids for h in em_hits)

    pen_hits = kb.search("pen weight structural walls")
    assert pen_hits
    assert any(h.domain == "architectural_literacy" for h in pen_hits)

    assert kb.search("   !? ") == []


def test_residential_vs_commercial_lighting_and_u0_fill() -> None:
    """EN 12464-1 workplace U0 fill must apply to workplaces/kitchens, NOT bedrooms/bathrooms."""
    kb = load_knowledge_db()
    assert kb.should_apply_u0_fill(RoomType.BEDROOM, is_commercial=False) is False
    assert kb.should_apply_u0_fill(RoomType.BATHROOM, is_commercial=False) is False
    assert kb.should_apply_u0_fill(RoomType.LIVING_ROOM, is_commercial=False) is False
    assert kb.should_apply_u0_fill(RoomType.KITCHEN, is_commercial=False) is True
    assert kb.should_apply_u0_fill(RoomType.OPEN_OFFICE, is_commercial=True) is True

    # 22 m² bedroom must be bounded to residential layered lighting (<= 3 fixtures)
    min_b, max_b, w_b = kb.compute_luminaire_count_bounds(
        RoomType.BEDROOM, 22.0, is_commercial=False
    )
    assert min_b == 1
    assert max_b <= 3
    assert w_b >= 18.0

    # Large commercial open office allows high luminaire ceiling
    _, max_off, w_off = kb.compute_luminaire_count_bounds(
        RoomType.OPEN_OFFICE, 120.0, is_commercial=True
    )
    assert max_off >= 20
    assert w_off >= 30.0


def test_socket_count_scales_with_area_and_perimeter() -> None:
    """Socket counts must scale realistically with room size instead of flat templates."""
    kb = load_knowledge_db()
    # Small 10 m² exam room / office must NOT get 10 twin sockets!
    small_off = kb.compute_room_socket_count(RoomType.OPEN_OFFICE, 10.0, 13.0, is_commercial=True)
    large_off = kb.compute_room_socket_count(RoomType.OPEN_OFFICE, 100.0, 44.0, is_commercial=True)
    assert 2 <= small_off <= 4
    assert large_off > small_off

    # Wet rooms never get standard 13A twin sockets (BS 7671 Section 701)
    assert kb.compute_room_socket_count(RoomType.BATHROOM, 8.0, 12.0, is_commercial=False) == 0
    assert kb.compute_room_socket_count(RoomType.ENSUITE, 6.0, 10.0, is_commercial=False) == 0


def test_life_safety_emergency_and_fire_rules() -> None:
    """Verify BS 5266-1 emergency lighting and BS 5839-1 multi-detector spacing."""
    kb = load_knowledge_db()
    # Residential bedroom: no emergency light; residential stairwell: emergency light (no exit sign)
    assert kb.requires_emergency_lighting(
        RoomType.BEDROOM, 16.0, is_commercial=False, is_multistorey=True
    ) == (False, 0, False)
    needs_em, cnt, needs_exit = kb.requires_emergency_lighting(
        RoomType.STAIRWELL, 12.0, is_commercial=False, is_multistorey=True
    )
    assert needs_em is True
    assert cnt == 1
    assert needs_exit is False

    # Commercial stairwell and long corridor: emergency lighting + exit sign
    c_em, c_cnt, c_exit = kb.requires_emergency_lighting(
        RoomType.CORRIDOR, 35.0, is_commercial=True, is_multistorey=True
    )
    assert c_em is True
    assert c_cnt >= 2
    assert c_exit is True

    # BS 5839-1: heat detector in kitchen, multi-smoke grid in 180 m² open office
    assert kb.compute_fire_detector_plan(RoomType.KITCHEN, 18.0) == ("heat", 1)
    kind, det_cnt = kb.compute_fire_detector_plan(RoomType.OPEN_OFFICE, 180.0)
    assert kind == "smoke"
    assert det_cnt == 3


def test_shaver_pir_wifi_mounting_heights_and_central_hvac() -> None:
    """Verify shaver sockets, commercial PIR, Wi-Fi AP scaling, Part M heights & central HVAC."""
    kb = load_knowledge_db()
    assert kb.requires_shaver_socket(RoomType.BATHROOM, is_commercial=False) is True
    assert kb.requires_shaver_socket(RoomType.ENSUITE, is_commercial=False) is True
    assert kb.requires_shaver_socket(RoomType.BATHROOM, is_commercial=True) is False

    assert kb.requires_pir_occupancy(RoomType.WC, is_commercial=True) is True
    assert kb.requires_pir_occupancy(RoomType.CORRIDOR, is_commercial=True) is True
    assert kb.requires_pir_occupancy(RoomType.WC, is_commercial=False) is False

    assert kb.get_mounting_height_mm("switch_general", is_commercial=False) == 1200.0
    assert kb.get_mounting_height_mm("switch_general", is_commercial=True) == 1050.0
    assert kb.get_mounting_height_mm("shaver_socket_zone2", is_commercial=False) == 1200.0

    assert kb.compute_wifi_ap_count(95.0) == 1
    assert kb.compute_wifi_ap_count(420.0) == 4
    assert (
        kb.compute_wifi_ap_count(5000.0)
        == kb.room_provisions.wifi_and_elv_rules.wifi_max_aps_per_floor
    )

    assert kb.uses_central_commercial_hvac(1500.0, 40, has_plant_room=True) is True
    assert kb.uses_central_commercial_hvac(200.0, 8, has_plant_room=True) is False
    assert kb.uses_central_commercial_hvac(1500.0, 40, has_plant_room=False) is False
