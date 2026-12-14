"""Strict Pydantic v2 schemas for the Hybrid Neuro-Symbolic Plan-to-CAD Agent."""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cyelec.models.building import BuildingModel, BuildingType, RoomType
from cyelec.models.electrical import ReviewFlag

AgentIngestMode = Literal["off", "opt_in", "auto", "force"]


def _clean_text(val: object, default: str, max_len: int) -> str:
    txt = str(val or "").strip()
    if not txt:
        return default
    return txt[:max_len]


class AgentIngestConfig(BaseModel):
    """Runtime configuration & hard safety/cost bounds for agentic architectural ingestion."""

    model_config = ConfigDict(extra="forbid")

    mode: AgentIngestMode = "off"
    vertex_project: str = ""
    vertex_location: str = "eu"
    triage_model: str = "gemini-3.5-flash-lite"
    extract_model: str = "gemini-3.5-flash-lite"
    critic_model: str = "gemini-3.5-flash-lite"
    escalation_model: str = "gemini-3.8-flash"
    escalation_align_threshold_pct: float = Field(default=85.0, ge=0.0, le=100.0)
    max_floors: int = Field(default=6, ge=1, le=12)
    max_critic_rounds: int = Field(default=2, ge=0, le=3)
    timeout_s: float = Field(default=45.0, gt=1.0, le=180.0)
    daily_cap_usd: float = Field(default=5.0, ge=0.0, le=1000.0)
    snap_mode: Literal["none", "neuro_symbolic"] = "neuro_symbolic"


class DimCalibrationSpec(BaseModel):
    """One printed architectural dimension callout anchored in 0..1000 crop coordinates."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    meters: float = Field(gt=0.1, lt=250.0)
    x1: float = Field(ge=0.0, le=1000.0)
    y1: float = Field(ge=0.0, le=1000.0)
    x2: float = Field(ge=0.0, le=1000.0)
    y2: float = Field(ge=0.0, le=1000.0)

    @field_validator("label", mode="before")
    @classmethod
    def _normalize_label(cls, val: object) -> str:
        return _clean_text(val, "DIM", 120)

    @field_validator("meters", mode="before")
    @classmethod
    def _normalize_meters(cls, val: object) -> object:
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fv = float(val)
            # Architectural drawings frequently print dimensions in mm (e.g., 3700 -> 3.7 m).
            if 250.0 <= fv <= 100_000.0:
                return round(fv / 1000.0, 4)
        return val


class SemanticRoomSpec(BaseModel):
    """Single room predicted in 0..1000 normalized floorplan coordinates."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=32)
    raw_label: str = Field(default="", max_length=120)
    room_type: RoomType
    poly: list[tuple[float, float]] = Field(min_length=3, max_length=64)
    is_open_plan_zone: bool = False
    is_outdoor: bool = False
    confidence: Literal["high", "medium", "low"] = "high"

    @field_validator("id", mode="before")
    @classmethod
    def _normalize_id(cls, val: object) -> str:
        return _clean_text(val, "R", 32)

    @field_validator("raw_label", mode="before")
    @classmethod
    def _normalize_raw_label(cls, val: object) -> str:
        return str(val or "").strip()[:120]

    @model_validator(mode="after")
    def _fill_empty_raw_label(self) -> SemanticRoomSpec:
        if not self.raw_label:
            self.raw_label = self.room_type.value.replace("_", " ").title()
        return self

    @field_validator("poly")
    @classmethod
    def _validate_poly_coords(cls, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for x, y in pts:
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError("Room polygon coordinates must be finite numbers.")
            out.append((max(0.0, min(1000.0, float(x))), max(0.0, min(1000.0, float(y)))))
        return out


class SemanticDoorSpec(BaseModel):
    """Architectural door anchor predicted in 0..1000 floorplan coordinates."""

    model_config = ConfigDict(extra="forbid")

    room_id: str = Field(min_length=1, max_length=32)
    x: float = Field(ge=0.0, le=1000.0)
    y: float = Field(ge=0.0, le=1000.0)
    width_mm: float = Field(default=850.0, gt=300.0, le=4500.0)
    angle_deg: float = 0.0
    swing_dir: Literal["cw", "ccw"] = "ccw"

    @field_validator("room_id", mode="before")
    @classmethod
    def _normalize_room_id(cls, val: object) -> str:
        return _clean_text(val, "R1", 32)

    @field_validator("width_mm", mode="before")
    @classmethod
    def _clamp_width(cls, val: object) -> object:
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fv = float(val)
            if 0.3 <= fv <= 4.5:
                fv *= 1000.0
            return max(350.0, min(4500.0, fv))
        return val


class SemanticWindowSpec(BaseModel):
    """Architectural window or sliding glazing segment in 0..1000 coordinates."""

    model_config = ConfigDict(extra="forbid")

    room_id: str = Field(min_length=1, max_length=32)
    x1: float = Field(ge=0.0, le=1000.0)
    y1: float = Field(ge=0.0, le=1000.0)
    x2: float = Field(ge=0.0, le=1000.0)
    y2: float = Field(ge=0.0, le=1000.0)

    @field_validator("room_id", mode="before")
    @classmethod
    def _normalize_room_id(cls, val: object) -> str:
        return _clean_text(val, "R1", 32)


class SemanticFixtureSpec(BaseModel):
    """Plumbing fixture bounding box in 0..1000 coordinates (drives BS 7671 Sec 701)."""

    model_config = ConfigDict(extra="forbid")

    room_id: str = Field(min_length=1, max_length=32)
    fixture_type: Literal["bathtub", "shower_tray", "basin", "wc", "sink"]
    box: tuple[float, float, float, float]

    @field_validator("room_id", mode="before")
    @classmethod
    def _normalize_room_id(cls, val: object) -> str:
        return _clean_text(val, "R1", 32)


class SemanticFurnitureSpec(BaseModel):
    """Architectural furniture block bounding box in 0..1000 coordinates."""

    model_config = ConfigDict(extra="forbid")

    room_id: str = Field(min_length=1, max_length=32)
    furniture_type: Literal[
        "bed",
        "tv",
        "sofa",
        "wardrobe",
        "dining_table",
        "kitchen_counter",
        "stove",
        "fridge",
    ]
    box: tuple[float, float, float, float]

    @field_validator("room_id", mode="before")
    @classmethod
    def _normalize_room_id(cls, val: object) -> str:
        return _clean_text(val, "R1", 32)


class FloorViewportHint(BaseModel):
    """Single top-down floor plan viewport isolated during Stage 1 sheet triage."""

    model_config = ConfigDict(extra="forbid")

    floor: str = Field(default="GF", min_length=1, max_length=16)
    page_index: int = Field(default=0, ge=0, le=60)
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0)
    explicit_scale_denom: int | None = Field(default=None, ge=10, le=500)
    notes: str = Field(default="", max_length=240)

    @field_validator("floor", mode="before")
    @classmethod
    def _normalize_floor(cls, val: object) -> str:
        return _clean_text(val, "GF", 16)

    @field_validator("notes", mode="before")
    @classmethod
    def _truncate_notes(cls, val: object) -> str:
        return str(val or "").strip()[:240]


class SheetTriageResult(BaseModel):
    """Stage 1 structured output: isolates true floorplans and rejects elevations/titleblocks."""

    model_config = ConfigDict(extra="forbid")

    is_architectural_floorplan: bool
    building_type: BuildingType = BuildingType.INDEPENDENT_HOUSE
    rejected_views: list[str] = Field(default_factory=list)
    floor_viewports: list[FloorViewportHint] = Field(default_factory=list)


class SemanticFloorSpec(BaseModel):
    """Complete Stage 2 semantic blueprint for one cropped floor."""

    model_config = ConfigDict(extra="forbid")

    floor: str = Field(default="GF", min_length=1, max_length=16)
    page_index: int = Field(default=0, ge=0, le=60)
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0)
    calibrations: list[DimCalibrationSpec] = Field(default_factory=list)
    explicit_scale_denom: int | None = Field(default=None, ge=10, le=500)
    rooms: list[SemanticRoomSpec] = Field(min_length=1)
    doors: list[SemanticDoorSpec] = Field(default_factory=list)
    windows: list[SemanticWindowSpec] = Field(default_factory=list)
    fixtures: list[SemanticFixtureSpec] = Field(default_factory=list)
    furniture: list[SemanticFurnitureSpec] = Field(default_factory=list)
    db_hint: tuple[float, float] | None = None

    @field_validator("floor", mode="before")
    @classmethod
    def _normalize_floor(cls, val: object) -> str:
        return _clean_text(val, "GF", 16)


class SemanticBuildingSpec(BaseModel):
    """Complete multi-floor semantic blueprint before parametric CAD reconstruction."""

    model_config = ConfigDict(extra="forbid")

    project_name: str = Field(min_length=1, max_length=200)
    building_type: BuildingType = BuildingType.INDEPENDENT_HOUSE
    floors: list[SemanticFloorSpec] = Field(min_length=1)


class CriticPatchOp(BaseModel):
    """Single deterministic surgical edit emitted by Stage 3 Visual Overlay Critic or user."""

    model_config = ConfigDict(extra="forbid")

    op: Literal[
        "update_room_poly",
        "add_room",
        "delete_room",
        "reclassify_room",
        "add_fixture",
        "add_door",
        "add_window",
        "scale_multiplier",
    ]
    floor: str = Field(default="GF", min_length=1, max_length=16)
    room_id: str | None = Field(default=None, max_length=32)
    room: SemanticRoomSpec | None = None
    poly: list[tuple[float, float]] | None = None
    room_type: RoomType | None = None
    raw_label: str | None = Field(default=None, max_length=120)
    fixture: SemanticFixtureSpec | None = None
    door: SemanticDoorSpec | None = None
    window: SemanticWindowSpec | None = None
    factor: float | None = Field(default=None, gt=0.2, lt=5.0)

    @field_validator("floor", mode="before")
    @classmethod
    def _normalize_floor(cls, val: object) -> str:
        return _clean_text(val, "GF", 16)

    @field_validator("raw_label", mode="before")
    @classmethod
    def _truncate_raw_label(cls, val: object) -> str | None:
        if val is None:
            return None
        txt = str(val).strip()[:120]
        return txt or None


class CriticAuditResult(BaseModel):
    """Stage 3 structured output auditing the 45%-opacity visual overlay diff."""

    model_config = ConfigDict(extra="forbid")

    alignment_pass: bool
    visual_defects: list[str] = Field(default_factory=list)
    patches: list[CriticPatchOp] = Field(default_factory=list)


class TokenUsageRecord(BaseModel):
    """Exact per-call token accounting and estimated USD spend."""

    model_config = ConfigDict(extra="forbid")

    stage: str
    model: str
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)
    est_usd: float = Field(ge=0.0)


class FloorOverlayArtifact(BaseModel):
    """Per-floor visual images & metrics for the 3-way review toggle in BlueprintReviewModal."""

    model_config = ConfigDict(extra="forbid")

    floor: str
    page_index: int = Field(default=0, ge=0)
    original_data_url: str
    overlay_data_url: str
    clean_cad_data_url: str = ""
    room_count: int = Field(ge=0)
    area_m2: float = Field(ge=0.0)
    wall_alignment_pct: float = Field(ge=0.0, le=100.0)
    scale_residual_pct: float = Field(ge=0.0)
    low_confidence_rooms: list[str] = Field(default_factory=list)
    critic_defects: list[str] = Field(default_factory=list)


class AgentIngestProvenance(BaseModel):
    """Auditable telemetry & provenance for one agentic reconstruction run."""

    model_config = ConfigDict(extra="forbid")

    provider: str
    models_used: list[str] = Field(default_factory=list)
    escalated: bool = False
    critic_rounds_run: int = Field(default=0, ge=0)
    mean_wall_alignment_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    total_input_tokens: int = Field(default=0, ge=0)
    total_output_tokens: int = Field(default=0, ge=0)
    est_cost_usd: float = Field(default=0.0, ge=0.0)
    elapsed_ms: int = Field(default=0, ge=0)
    usage: list[TokenUsageRecord] = Field(default_factory=list)
    rejected_views: list[str] = Field(default_factory=list)


class AgentIngestResult(BaseModel):
    """Complete output of the Hybrid Neuro-Symbolic Plan-to-CAD Reconstructor."""

    model_config = ConfigDict(extra="forbid")

    building: BuildingModel
    semantic_spec: SemanticBuildingSpec
    flags: list[ReviewFlag] = Field(default_factory=list)
    overlays: list[FloorOverlayArtifact] = Field(default_factory=list)
    recreated_dxf_text: str = ""
    recreated_dxf_filename: str = "reconstructed_arch.dxf"
    needs_review: bool = False
    provenance: AgentIngestProvenance
