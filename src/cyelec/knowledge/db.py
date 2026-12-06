"""Typed loader, engineering query helpers & SQLite FTS5 search index for CyElec Knowledge DB."""

from __future__ import annotations

import math
import sqlite3
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml

from cyelec.knowledge.models import (
    ArchitecturalLiteracyKB,
    CircuitAndProtectionKB,
    DraftingAndSymbolsKB,
    KnowledgeReference,
    KnowledgeSearchHit,
    ReferencesCatalog,
    RoomElectricalProvision,
    RoomElectricalProvisionsKB,
)
from cyelec.models.building import RoomType
from cyelec.standards_loader import resolve_standards_dir


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Knowledge DB YAML file missing: {path}")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with path.open("r", encoding="utf-8") as fh:
        raw = yaml.load(fh, Loader=loader)  # nosec B506
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {path}")
    return raw


class EngineeringKnowledgeDB:
    """Queryable, citation-verified electrical & architectural engineering Knowledge DB."""

    def __init__(
        self,
        *,
        references_catalog: ReferencesCatalog,
        arch_literacy: ArchitecturalLiteracyKB,
        room_provisions: RoomElectricalProvisionsKB,
        circuit_rules: CircuitAndProtectionKB,
        drafting: DraftingAndSymbolsKB,
    ) -> None:
        self.references_catalog = references_catalog
        self.references_by_id: dict[str, KnowledgeReference] = {
            r.ref_id: r for r in references_catalog.references
        }
        self.arch_literacy = arch_literacy
        self.room_provisions = room_provisions
        self.circuit_rules = circuit_rules
        self.drafting = drafting
        self._fts_conn: sqlite3.Connection | None = None
        self._fts_lock = threading.Lock()
        self._validate_citations()

    def _validate_citations(self) -> None:
        """Verify every ref_id cited anywhere in the Knowledge DB exists in references.yaml."""
        known = set(self.references_by_id.keys())
        all_cited: list[tuple[str, list[str]]] = [
            ("pen_weight_hierarchy", self.arch_literacy.pen_weight_hierarchy.ref_ids),
            ("non_room_exclusion_rules", self.arch_literacy.non_room_exclusion_rules.ref_ids),
            ("door_and_window_signatures", self.arch_literacy.door_and_window_signatures.ref_ids),
            ("multistorey_and_stair_rules", self.arch_literacy.multistorey_and_stair_rules.ref_ids),
            ("mounting_heights_mm", self.room_provisions.mounting_heights_mm.ref_ids),
            ("fire_detection_rules", self.room_provisions.fire_detection_rules.ref_ids),
            ("wifi_and_elv_rules", self.room_provisions.wifi_and_elv_rules.ref_ids),
            ("circuit_subdivision", self.circuit_rules.circuit_subdivision.ref_ids),
            ("multi_unit_appliance_policy", self.circuit_rules.multi_unit_appliance_policy.ref_ids),
            ("commercial_hvac_policy", self.circuit_rules.commercial_hvac_policy.ref_ids),
            ("life_safety_circuits", self.circuit_rules.life_safety_circuits.ref_ids),
            ("switch_tagging_conventions", self.drafting.switch_tagging_conventions.ref_ids),
        ]
        for rtype, prov in self.room_provisions.rooms.items():
            all_cited.append((f"room:{rtype.value}", prov.ref_ids))
        for sym_key, sym in self.drafting.device_symbols.items():
            all_cited.append((f"symbol:{sym_key}", sym.ref_ids))

        missing: list[str] = []
        for section, refs in all_cited:
            for rid in refs:
                if rid not in known:
                    missing.append(f"{section} -> {rid}")
        if missing:
            raise ValueError(f"Knowledge DB contains unknown citation ref_id(s): {missing}")

        missing_rooms = [rt.value for rt in RoomType if rt not in self.room_provisions.rooms]
        if missing_rooms:
            raise ValueError(f"Knowledge DB missing room provisions for: {missing_rooms}")

    def _build_fts_index(self) -> sqlite3.Connection:
        """Build an in-memory SQLite FTS5 full-text index across all Knowledge DB rules."""
        conn = sqlite3.connect(":memory:", check_same_thread=False)
        conn.execute(
            "CREATE VIRTUAL TABLE kb_entries USING fts5("
            "entry_id UNINDEXED, domain, title, body, ref_ids UNINDEXED)"
        )
        rows: list[tuple[str, str, str, str, str]] = []
        for ref in self.references_catalog.references:
            body = f"{ref.author_or_body} | {ref.edition} | {ref.scope} | " + " ; ".join(
                ref.key_clauses
            )
            rows.append((f"ref:{ref.ref_id}", "reference", ref.title, body, ref.ref_id))

        rows.append(
            (
                "arch:pen_weight_hierarchy",
                "architectural_literacy",
                "CAD Pen Weight Hierarchy (Structural Walls vs Dimensions)",
                self.arch_literacy.pen_weight_hierarchy.summary,
                ",".join(self.arch_literacy.pen_weight_hierarchy.ref_ids),
            )
        )
        rows.append(
            (
                "arch:non_room_exclusions",
                "architectural_literacy",
                "Non-Room Void, Shaft, Dimension Box & Revision Cloud Exclusions",
                " ".join(
                    self.arch_literacy.non_room_exclusion_rules.excluded_void_keywords
                    + self.arch_literacy.non_room_exclusion_rules.excluded_annotation_patterns
                ),
                ",".join(self.arch_literacy.non_room_exclusion_rules.ref_ids),
            )
        )
        rows.append(
            (
                "circuit:multi_unit_appliances",
                "circuits",
                "Multi-Unit Residential Kitchen & Utility Dedicated Appliances",
                self.circuit_rules.multi_unit_appliance_policy.summary,
                ",".join(self.circuit_rules.multi_unit_appliance_policy.ref_ids),
            )
        )
        rows.append(
            (
                "circuit:commercial_hvac",
                "circuits",
                "Commercial Central HVAC Plant vs Split A/C Policy",
                self.circuit_rules.commercial_hvac_policy.summary,
                ",".join(self.circuit_rules.commercial_hvac_policy.ref_ids),
            )
        )
        fd = self.room_provisions.fire_detection_rules
        rows.append(
            (
                "fire:bs5839_spacing",
                "life_safety",
                "BS 5839-1 & BS 5839-6 Fire Detector Spacing & Call Points",
                (
                    f"Smoke radius {fd.smoke_max_radius_m}m ({fd.smoke_max_area_per_detector_m2}m2)"
                    f", heat radius {fd.heat_max_radius_m}m ({fd.heat_max_area_per_detector_m2}m2)"
                    f", MCP travel <= {fd.mcp_max_travel_m}m, {fd.commercial_grade}, "
                    f"{fd.domestic_grade}"
                ),
                ",".join(fd.ref_ids),
            )
        )
        for rtype, prov in self.room_provisions.rooms.items():
            body = (
                f"Room {rtype.value}: target {prov.target_lux} lux, U0>={prov.u0_min}, "
                f"UGR<={prov.ugr_max}, CRI>={prov.cri_min}, "
                f"res sockets {prov.socket_res_min}..{prov.socket_res_max}, "
                f"comm sockets {prov.socket_comm_min}..{prov.socket_comm_max}, "
                f"shaver={prov.shaver_socket_required}, emergency={prov.emergency_luminaire_mode}, "
                f"exit_sign={prov.exit_sign_commercial}, fire={prov.fire_detector_type}, "
                f"pir_occ={prov.pir_occupancy_commercial}, two_way={prov.two_way_switch_preferred}"
            )
            rows.append(
                (
                    f"room:{rtype.value}",
                    "room_provision",
                    f"Room Electrical Provision: {rtype.value}",
                    body,
                    ",".join(prov.ref_ids),
                )
            )
        for sym_key, sym in self.drafting.device_symbols.items():
            rows.append(
                (
                    f"symbol:{sym_key}",
                    "drafting",
                    f"IEC 60617 Symbol {sym.code}: {sym.label_en}",
                    f"{sym.label_en} | {sym.label_el} | DXF {sym.dxf_block} on {sym.dxf_layer}",
                    ",".join(sym.ref_ids),
                )
            )
        conn.executemany("INSERT INTO kb_entries VALUES (?, ?, ?, ?, ?)", rows)
        conn.commit()
        return conn

    def close(self) -> None:
        """Close the lazily created in-memory SQLite FTS5 connection, if open."""
        with self._fts_lock:
            conn = self._fts_conn
            self._fts_conn = None
            if conn is not None:
                conn.close()

    def search(self, query: str, *, limit: int = 8) -> list[KnowledgeSearchHit]:
        """Full-text search across cited Knowledge DB entries using SQLite FTS5."""
        cleaned = "".join(c if c.isalnum() else " " for c in query)
        tokens = [t for t in cleaned.split() if len(t) > 1]
        if not tokens:
            return []
        fts_expr = " OR ".join(f"{t}*" for t in tokens[:8])
        with self._fts_lock:
            if self._fts_conn is None:
                self._fts_conn = self._build_fts_index()
            rows = self._fts_conn.execute(
                "SELECT entry_id, domain, title, snippet(kb_entries, 3, '[', ']', '...', 24), "
                "ref_ids FROM kb_entries WHERE kb_entries MATCH ? ORDER BY rank LIMIT ?",
                (fts_expr, max(1, limit)),
            ).fetchall()
        return [
            KnowledgeSearchHit(
                entry_id=str(row[0]),
                domain=str(row[1]),
                title=str(row[2]),
                snippet=str(row[3]),
                ref_ids=[r for r in str(row[4]).split(",") if r],
            )
            for row in rows
        ]

    # ------------------------------------------------------------------
    # Typed Engineering Query Helpers consumed directly by CyElec stages
    # ------------------------------------------------------------------

    def get_room_provision(self, room_type: RoomType) -> RoomElectricalProvision:
        """Return the authoritative electrical provision entry for a RoomType."""
        return self.room_provisions.rooms[room_type]

    def should_apply_u0_fill(self, room_type: RoomType, *, is_commercial: bool) -> bool:
        """Return True if workplace EN 12464-1 U0 uniformity downlight fill applies."""
        prov = self.get_room_provision(room_type)
        return (
            prov.apply_workplace_u0_fill_commercial
            if is_commercial
            else prov.apply_workplace_u0_fill_residential
        )

    def compute_luminaire_count_bounds(
        self,
        room_type: RoomType,
        area_m2: float,
        *,
        is_commercial: bool,
    ) -> tuple[int, int, float]:
        """Return (min_points, max_points, nominal_fixture_watts) calibrated by Knowledge DB."""
        prov = self.get_room_provision(room_type)
        if is_commercial:
            max_pts = 24 if area_m2 >= 60.0 else 16
            return prov.residential_min_luminaires, max_pts, prov.commercial_fixture_watts
        # Residential layered lighting (Schneider EIG Ch. Q / EN 12464 Scope / T8-77-02):
        # avoid workplace corner-to-corner downlight saturation in bedrooms/bathrooms/lounges.
        area_based = max(
            prov.residential_min_luminaires,
            math.ceil(max(area_m2, 1.0) / prov.residential_max_m2_per_luminaire),
        )
        cap = min(prov.residential_max_luminaires, area_based)
        return prov.residential_min_luminaires, max(1, cap), prov.residential_fixture_watts

    def compute_room_socket_count(
        self,
        room_type: RoomType,
        area_m2: float,
        perimeter_m: float,
        *,
        is_commercial: bool,
    ) -> int:
        """Compute area/perimeter-scaled twin 13A socket count (DIN 18015-2 / Schneider EIG)."""
        prov = self.get_room_provision(room_type)
        if is_commercial:
            if prov.socket_comm_max <= 0:
                return 0
            area_cnt = math.ceil(max(area_m2, 1.0) / prov.socket_comm_area_step_m2)
            return max(prov.socket_comm_min, min(prov.socket_comm_max, area_cnt))
        if prov.socket_res_max <= 0:
            return 0
        area_cnt = math.ceil(max(area_m2, 1.0) / prov.socket_res_area_step_m2)
        perim_cnt = math.ceil(max(perimeter_m, 1.0) / prov.socket_res_perim_step_m)
        scaled = max(area_cnt, round((area_cnt + perim_cnt) * 0.5))
        return max(prov.socket_res_min, min(prov.socket_res_max, scaled))

    def requires_emergency_lighting(
        self,
        room_type: RoomType,
        area_m2: float,
        *,
        is_commercial: bool,
        is_multistorey: bool = False,
        is_communal: bool = False,
    ) -> tuple[bool, int, bool]:
        """Return (needs_emergency_luminaire, luminaire_count, needs_exit_sign) per BS 5266-1."""
        prov = self.get_room_provision(room_type)
        mode = prov.emergency_luminaire_mode
        needs_em = False
        if mode == "always":
            needs_em = True
        elif mode == "commercial_always":
            needs_em = is_commercial or is_communal
        elif mode == "commercial_large":
            needs_em = (
                is_commercial or is_communal
            ) and area_m2 >= prov.emergency_area_threshold_m2

        # Residential multi-storey stairwell escape lighting (BS 5266-1 / Schneider EIG)
        ls_rules = self.circuit_rules.life_safety_circuits
        allow_res_stair = ls_rules.emergency_lighting_residential_multistorey_stairwell
        if (
            not is_commercial
            and not is_communal
            and room_type == RoomType.STAIRWELL
            and not is_multistorey
            and not allow_res_stair
        ):
            needs_em = False

        if not needs_em:
            return False, 0, False

        # BS 5266-1 escape route redundancy (>=2 luminaires on long corridors / open areas)
        if (is_commercial or is_communal) and room_type in (
            RoomType.CORRIDOR,
            RoomType.COMMON_LOBBY,
            RoomType.PARKING_PILOTIS,
            RoomType.UNDERGROUND_GARAGE,
            RoomType.OPEN_OFFICE,
            RoomType.RETAIL_FLOOR,
            RoomType.WAREHOUSE,
        ):
            count = max(1, min(6, math.ceil(area_m2 / 55.0)))
            if (
                room_type
                in (
                    RoomType.CORRIDOR,
                    RoomType.PARKING_PILOTIS,
                    RoomType.UNDERGROUND_GARAGE,
                )
                and area_m2 >= 18.0
            ):
                count = max(2, count)
        elif room_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE):
            count = max(2, min(6, math.ceil(area_m2 / 60.0)))
        else:
            count = 1

        needs_exit = bool(
            (
                is_commercial
                or is_communal
                or room_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE)
            )
            and prov.exit_sign_commercial
        )
        return True, count, needs_exit

    def compute_fire_detector_plan(
        self,
        room_type: RoomType,
        area_m2: float,
    ) -> tuple[Literal["smoke", "heat", "none"], int]:
        """Return (detector_type, count) respecting BS 5839-1 7.5 m smoke / 5.3 m heat spacing."""
        prov = self.get_room_provision(room_type)
        dtype = prov.fire_detector_type
        if dtype == "none":
            return "none", 0
        fd = self.room_provisions.fire_detection_rules
        max_area = (
            fd.heat_max_area_per_detector_m2
            if dtype == "heat"
            else fd.smoke_max_area_per_detector_m2
        )
        count = max(1, min(12, math.ceil(max(area_m2, 1.0) / max_area)))
        return dtype, count

    def requires_shaver_socket(self, room_type: RoomType, *, is_commercial: bool) -> bool:
        """Return True if a BS EN 61558-2-5 Zone-2 shaver unit is required."""
        if is_commercial:
            return False
        return self.get_room_provision(room_type).shaver_socket_required

    def requires_pir_occupancy(
        self,
        room_type: RoomType,
        *,
        is_commercial: bool,
        is_communal: bool = False,
    ) -> bool:
        """Return True if a lighting PIR occupancy sensor should be placed."""
        if room_type in (RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE):
            return True
        if is_communal and room_type in (RoomType.COMMON_LOBBY, RoomType.STAIRWELL):
            return True
        if not is_commercial:
            return False
        return self.get_room_provision(room_type).pir_occupancy_commercial

    def get_mounting_height_mm(self, key: str, *, is_commercial: bool) -> float:
        """Return authoritative mounting height in mm AFFL (IET Part M / BS 8300 / Cyprus EAC)."""
        table = (
            self.room_provisions.mounting_heights_mm.commercial
            if is_commercial
            else self.room_provisions.mounting_heights_mm.domestic
        )
        return float(table.get(key, 1200.0))

    def compute_wifi_ap_count(self, floor_area_m2: float) -> int:
        """Return BS 6701 / EN 50173 PoE Wi-Fi AP count for one floor (~1 AP per 120 m²)."""
        rules = self.room_provisions.wifi_and_elv_rules
        raw = max(1, math.ceil(max(floor_area_m2, 1.0) / rules.wifi_max_area_per_ap_m2))
        return min(rules.wifi_max_aps_per_floor, raw)

    def uses_central_commercial_hvac(
        self,
        total_area_m2: float,
        room_count: int,
        *,
        has_plant_room: bool,
    ) -> bool:
        """Return True if a commercial building should use central 3P HVAC instead of split A/Cs."""
        pol = self.circuit_rules.commercial_hvac_policy
        return bool(
            has_plant_room
            and (
                total_area_m2 >= pol.central_plant_area_threshold_m2
                or room_count >= pol.central_plant_room_threshold
            )
        )


@lru_cache(maxsize=4)
def load_knowledge_db(kdb_dir: Path | None = None) -> EngineeringKnowledgeDB:
    """Load, schema-validate, and cross-verify the CyElec Engineering Knowledge DB."""
    base = kdb_dir if kdb_dir is not None else (resolve_standards_dir() / "knowledge_db")
    return EngineeringKnowledgeDB(
        references_catalog=ReferencesCatalog.model_validate(_load_yaml(base / "references.yaml")),
        arch_literacy=ArchitecturalLiteracyKB.model_validate(
            _load_yaml(base / "architectural_literacy.yaml")
        ),
        room_provisions=RoomElectricalProvisionsKB.model_validate(
            _load_yaml(base / "room_electrical_provisions.yaml")
        ),
        circuit_rules=CircuitAndProtectionKB.model_validate(
            _load_yaml(base / "circuit_and_protection_rules.yaml")
        ),
        drafting=DraftingAndSymbolsKB.model_validate(
            _load_yaml(base / "drafting_and_symbols.yaml")
        ),
    )
