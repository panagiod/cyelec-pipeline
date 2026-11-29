"""Strict Pydantic v2 domain models for the CyElec Engineering Knowledge DB."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from cyelec.models.building import RoomType


class KnowledgeReference(BaseModel):
    """Authoritative engineering book, standard, or empirical benchmark reference."""

    model_config = ConfigDict(extra="forbid")

    ref_id: str
    title: str
    author_or_body: str
    edition: str
    scope: str
    key_clauses: list[str] = Field(default_factory=list)


class ReferencesCatalog(BaseModel):
    """Top-level bibliography file schema (standards/knowledge_db/references.yaml)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    db_version: str
    references: list[KnowledgeReference]


class PenWeightHierarchyRules(BaseModel):
    """ISO 128 / US NCS adaptive CAD pen-weight classification rules."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    summary: str
    heavy_to_mode_ratio_min: float = Field(gt=1.0)
    absolute_heavy_floor_pt: float = Field(gt=0.0)
    min_heavy_segments: int = Field(ge=1)
    max_heavy_share_of_total: float = Field(gt=0.0, le=1.0)
    bridging_thin_opening_min_mm: float = Field(gt=0.0)
    bridging_thin_opening_max_mm: float = Field(gt=0.0)
    wall_endpoint_touch_tol_mm: float = Field(gt=0.0)


class NonRoomExclusionRules(BaseModel):
    """Geometric & semantic criteria for excluding shafts, voids, and CAD annotations."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    min_habitable_area_m2: float = Field(gt=0.0)
    max_room_area_m2: float = Field(gt=0.0)
    min_compactness_ratio: float = Field(gt=0.0)
    dimension_chain_strip_max_width_mm: float = Field(gt=0.0)
    dimension_chain_min_aspect_ratio: float = Field(gt=1.0)
    callout_circle_max_area_m2: float = Field(gt=0.0)
    callout_circle_min_circularity: float = Field(gt=0.0, le=1.0)
    excluded_void_keywords: list[str]
    excluded_annotation_patterns: list[str]


class DoorAndWindowSignatures(BaseModel):
    """Architectural opening geometry signatures for CAD/PDF extraction."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    door_width_min_mm: float = Field(gt=0.0)
    door_width_max_mm: float = Field(gt=0.0)
    door_arc_sweep_deg_min: float = Field(gt=0.0)
    door_arc_sweep_deg_max: float = Field(gt=0.0)
    window_width_min_mm: float = Field(gt=0.0)
    window_width_max_mm: float = Field(gt=0.0)
    window_exterior_wall_max_dist_mm: float = Field(gt=0.0)
    switch_latch_offset_past_door_mm: float = Field(gt=0.0)
    switch_wet_room_outside_offset_mm: float = Field(gt=0.0)


class MultistoreyAndStairRules(BaseModel):
    """Multi-floor splitting & BIM/PDF staircase recognition parameters."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    bim_stair_reclassifies_generic_space: bool
    bim_stair_overlap_min_ratio: float = Field(gt=0.0, le=1.0)
    bim_compact_stair_space_max_m2: float = Field(gt=0.0)
    pdf_side_by_side_floor_split_enabled: bool
    room_hint_stems_extra: list[str]


class ArchitecturalLiteracyKB(BaseModel):
    """Architectural drawing literacy ruleset."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    db_version: str
    pen_weight_hierarchy: PenWeightHierarchyRules
    non_room_exclusion_rules: NonRoomExclusionRules
    door_and_window_signatures: DoorAndWindowSignatures
    multistorey_and_stair_rules: MultistoreyAndStairRules


class MountingHeightsTable(BaseModel):
    """IET Part M / BS 8300 / Cyprus EAC accessory mounting heights (mm AFFL)."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    domestic: dict[str, float]
    commercial: dict[str, float]


class FireDetectionRules(BaseModel):
    """BS 5839-1 & BS 5839-6 detector spacing and fire alarm rules."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    smoke_max_radius_m: float = Field(gt=0.0)
    smoke_max_area_per_detector_m2: float = Field(gt=0.0)
    heat_max_radius_m: float = Field(gt=0.0)
    heat_max_area_per_detector_m2: float = Field(gt=0.0)
    min_wall_clearance_mm: float = Field(ge=0.0)
    min_luminaire_clearance_mm: float = Field(ge=0.0)
    min_ac_diffuser_clearance_mm: float = Field(ge=0.0)
    mcp_max_travel_m: float = Field(gt=0.0)
    commercial_grade: str
    domestic_grade: str


class WifiAndElvRules(BaseModel):
    """BS 6701 / EN 50173 indoor Wi-Fi AP & structured cabling provisioning rules."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    wifi_max_area_per_ap_m2: float = Field(gt=0.0)
    wifi_max_aps_per_floor: int = Field(ge=1)
    data_outlets_per_office_m2: float = Field(gt=0.0)
    data_outlets_commercial_max_per_room: int = Field(ge=1)


class RoomElectricalProvision(BaseModel):
    """Authoritative electrical design provision for one canonical RoomType."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    target_lux: int = Field(ge=20)
    u0_min: float = Field(gt=0.0, le=1.0)
    ugr_max: int = Field(ge=10, le=35)
    cri_min: int = Field(ge=60, le=100)
    apply_workplace_u0_fill_residential: bool
    apply_workplace_u0_fill_commercial: bool
    residential_fixture_watts: float = Field(gt=0.0)
    commercial_fixture_watts: float = Field(gt=0.0)
    residential_max_m2_per_luminaire: float = Field(gt=0.0)
    residential_min_luminaires: int = Field(ge=1)
    residential_max_luminaires: int = Field(ge=1)
    socket_res_min: int = Field(ge=0)
    socket_res_area_step_m2: float = Field(gt=0.0)
    socket_res_perim_step_m: float = Field(gt=0.0)
    socket_res_max: int = Field(ge=0)
    socket_comm_min: int = Field(ge=0)
    socket_comm_area_step_m2: float = Field(gt=0.0)
    socket_comm_max: int = Field(ge=0)
    shaver_socket_required: bool
    emergency_luminaire_mode: Literal["always", "commercial_always", "commercial_large", "never"]
    emergency_area_threshold_m2: float = Field(ge=0.0)
    exit_sign_commercial: bool
    fire_detector_type: Literal["smoke", "heat", "none"]
    pir_occupancy_commercial: bool
    two_way_switch_preferred: bool
    dimmer_preferred_residential: bool


class RoomElectricalProvisionsKB(BaseModel):
    """Top-level room provisions file schema."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    db_version: str
    mounting_heights_mm: MountingHeightsTable
    fire_detection_rules: FireDetectionRules
    wifi_and_elv_rules: WifiAndElvRules
    rooms: dict[RoomType, RoomElectricalProvision]


class CircuitSubdivisionRules(BaseModel):
    """BS 7671 + EAC + Schneider EIG circuit subdivision parameters."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    lighting_max_area_per_circuit_m2: float = Field(gt=0.0)
    lighting_max_connected_w: float = Field(gt=0.0)
    socket_ring_max_area_m2: float = Field(gt=0.0)
    min_spare_ways_ratio: float = Field(gt=0.0, lt=1.0)
    recommended_spare_ways_ratio: float = Field(gt=0.0, lt=1.0)
    max_phase_imbalance_pct: float = Field(gt=0.0)


class MultiUnitAppliancePolicy(BaseModel):
    """Per-unit residential kitchen & utility dedicated appliance rules."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    summary: str
    residential_per_room_appliance_types: list[RoomType]
    max_residential_kitchen_units: int = Field(ge=1)
    max_residential_utility_units: int = Field(ge=1)
    min_distinct_kitchen_area_m2: float = Field(gt=0.0)
    min_distinct_utility_area_m2: float = Field(gt=0.0)


class CommercialHvacPolicy(BaseModel):
    """Commercial central HVAC plant vs individual split A/C policy."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    summary: str
    central_plant_area_threshold_m2: float = Field(gt=0.0)
    central_plant_room_threshold: int = Field(ge=1)
    always_split_ac_commercial_rooms: list[RoomType]


class LifeSafetyCircuitsPolicy(BaseModel):
    """BS 5266-1 & BS 5839-1 dedicated circuit & load policy."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    emergency_lighting_dedicated_rcbo: bool
    fire_alarm_dedicated_rcbo: bool
    smoke_detection_dedicated_rcbo: bool
    emergency_watts_per_luminaire: float = Field(gt=0.0)
    exit_sign_watts_per_unit: float = Field(gt=0.0)
    fire_alarm_min_load_w: float = Field(gt=0.0)
    emergency_lighting_min_load_w: float = Field(gt=0.0)
    emergency_lighting_residential_multistorey_stairwell: bool


class CircuitAndProtectionKB(BaseModel):
    """Top-level circuit & protection rules file schema."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    db_version: str
    circuit_subdivision: CircuitSubdivisionRules
    multi_unit_appliance_policy: MultiUnitAppliancePolicy
    commercial_hvac_policy: CommercialHvacPolicy
    life_safety_circuits: LifeSafetyCircuitsPolicy


class DeviceSymbolSpec(BaseModel):
    """IEC 60617 symbol metadata for a placed electrical device."""

    model_config = ConfigDict(extra="forbid")

    code: str
    dxf_block: str
    dxf_layer: str
    discipline: Literal["lighting", "power", "elv"]
    label_en: str
    label_el: str
    ref_ids: list[str]


class SwitchTaggingConventions(BaseModel):
    """BS 7671 / IEC 60617 switch-group alpha-tagging & legend conventions."""

    model_config = ConfigDict(extra="forbid")

    ref_ids: list[str]
    alpha_tags: list[str]
    render_circuit_and_switch_letter_on_lighting_sheet: bool
    render_mounting_height_schedule_box: bool
    stairwell_mandatory_two_way: bool


class DraftingAndSymbolsKB(BaseModel):
    """Top-level drafting & symbols rules file schema."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    db_version: str
    device_symbols: dict[str, DeviceSymbolSpec]
    switch_tagging_conventions: SwitchTaggingConventions


class KnowledgeSearchHit(BaseModel):
    """Single cited search hit returned from the Knowledge DB SQLite FTS5 index."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str
    domain: str
    title: str
    snippet: str
    ref_ids: list[str]
