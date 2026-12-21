"""Typed YAML loader and validator for versioned BS 7671 & Cyprus EAC standards tables."""

from __future__ import annotations

import os
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from cyelec.models.building import BuildingType, RoomType
from cyelec.models.electrical import BreakerCurve, CircuitCategory, EacProfile, EarthingSystem

InstallationMethod = Literal["A", "B", "C", "D", "E", "F"]
InsulationType = Literal["pvc_70c", "xlpe_90c", "fp_cwz"]
ConductorMaterial = Literal["copper", "aluminium"]
GroupingArrangement = Literal["bunched_enclosed", "perforated_tray"]


class CableConstants(BaseModel):
    """Physical and regulatory cable calculation constants."""

    model_config = ConfigDict(extra="forbid")

    reference_ambient_c: int
    reference_ground_ambient_c: int = 20
    temp_resistance_multiplier_70c: float
    temp_resistance_multiplier_90c: float = 1.28
    adiabatic_k_pvc_copper: float
    adiabatic_k_xlpe_copper: float = 143.0
    adiabatic_k_pvc_aluminium: float = 76.0
    adiabatic_k_xlpe_aluminium: float = 94.0
    adiabatic_k_fp_cwz_copper: float = 115.0
    ring_final_min_iz_a: float
    ring_final_min_cable_mm2: float


class CableEntry(BaseModel):
    """Tabulated Appendix 4 copper/aluminium cable properties for a single cross-sectional area."""

    model_config = ConfigDict(extra="forbid")

    size_mm2: float = Field(gt=0.0)
    default_cpc_mm2: float = Field(gt=0.0)
    method_a_1p_a: float | None = Field(default=None, gt=0.0)
    method_a_3p_a: float | None = Field(default=None, gt=0.0)
    method_b_1p_a: float = Field(gt=0.0)
    method_b_3p_a: float = Field(gt=0.0)
    method_c_1p_a: float = Field(gt=0.0)
    method_c_3p_a: float = Field(gt=0.0)
    method_d_1p_a: float | None = Field(default=None, gt=0.0)
    method_d_3p_a: float | None = Field(default=None, gt=0.0)
    method_e_1p_a: float | None = Field(default=None, gt=0.0)
    method_e_3p_a: float | None = Field(default=None, gt=0.0)
    method_f_1p_a: float | None = Field(default=None, gt=0.0)
    method_f_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_a_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_a_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_b_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_b_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_c_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_c_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_d_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_d_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_e_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_e_3p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_f_1p_a: float | None = Field(default=None, gt=0.0)
    xlpe_method_f_3p_a: float | None = Field(default=None, gt=0.0)
    mv_per_a_per_m_1p: float = Field(gt=0.0)
    mv_per_a_per_m_3p: float = Field(gt=0.0)
    r20_mohm_per_m: float = Field(gt=0.0)
    x_mohm_per_m: float = Field(default=0.0, ge=0.0)


class CableStandards(BaseModel):
    """Validated BS 7671 Appendix 4 cable table (Copper & Aluminium, Methods A–F)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    constants: CableConstants
    cables: list[CableEntry] = Field(min_length=1)
    aluminium_cables: list[CableEntry] = Field(default_factory=list)
    extra_cpc_r20_mohm_per_m: dict[float, float] = Field(default_factory=dict)
    ca_ambient: dict[Literal["pvc_70c", "xlpe_90c"], dict[int, float]]
    ca_ground: dict[Literal["pvc_70c", "xlpe_90c"], dict[int, float]] = Field(default_factory=dict)
    cs_soil_resistivity: dict[float, float] = Field(default_factory=dict)
    cg_grouping: dict[int, float]
    cg_grouping_perforated_tray: dict[int, float] = Field(default_factory=dict)
    ci_thermal_insulation: dict[int, float]

    def _table_for_material(self, material: ConductorMaterial = "copper") -> list[CableEntry]:
        if material == "aluminium":
            if not self.aluminium_cables:
                raise KeyError("Aluminium cable table is not populated in bs7671_cables.yaml")
            return self.aluminium_cables
        return self.cables

    def sorted_cables(self, material: ConductorMaterial = "copper") -> list[CableEntry]:
        """Return cable entries ordered ascending by size_mm2 for copper or aluminium."""
        return sorted(self._table_for_material(material), key=lambda c: c.size_mm2)

    def get_cable(self, size_mm2: float, material: ConductorMaterial = "copper") -> CableEntry:
        """Look up a cable entry by exact cross-sectional area and conductor material."""
        for entry in self._table_for_material(material):
            if abs(entry.size_mm2 - size_mm2) < 1e-6:
                return entry
        raise KeyError(f"Unsupported {material} cable size: {size_mm2} mm²")

    def get_r20_mohm_per_m(self, size_mm2: float, material: ConductorMaterial = "copper") -> float:
        """Return 20°C resistance in mΩ/m for a line or CPC conductor size."""
        for entry in self._table_for_material(material):
            if abs(entry.size_mm2 - size_mm2) < 1e-6:
                return entry.r20_mohm_per_m
        if material == "copper":
            for extra_size, r20 in self.extra_cpc_r20_mohm_per_m.items():
                if abs(extra_size - size_mm2) < 1e-6:
                    return r20
        # Aluminium CPC fallback: if smaller copper CPC or intermediate size is requested
        for entry in self.cables:
            if abs(entry.size_mm2 - size_mm2) < 1e-6:
                return entry.r20_mohm_per_m * (1.64 if material == "aluminium" else 1.0)
        raise KeyError(f"No 20°C resistance value for {material} conductor size: {size_mm2} mm²")

    def get_x_mohm_per_m(self, size_mm2: float, material: ConductorMaterial = "copper") -> float:
        """Return 50 Hz AC inductive reactance in mΩ/m for a conductor size."""
        for entry in self._table_for_material(material):
            if abs(entry.size_mm2 - size_mm2) < 1e-6:
                return entry.x_mohm_per_m
        for entry in self.cables:
            if abs(entry.size_mm2 - size_mm2) < 1e-6:
                return entry.x_mohm_per_m
        return 0.0

    def get_ca(self, ambient_temp_c: int, insulation: InsulationType) -> float:
        """Look up Table 4B1 ambient rating factor (conservatively stepping up if intermediate)."""
        table_key: Literal["pvc_70c", "xlpe_90c"] = (
            "xlpe_90c" if insulation == "xlpe_90c" else "pvc_70c"
        )
        table = self.ca_ambient[table_key]
        if ambient_temp_c in table:
            return table[ambient_temp_c]
        sorted_temps = sorted(table)
        if ambient_temp_c < sorted_temps[0]:
            return table[sorted_temps[0]]
        for temp in sorted_temps:
            if temp >= ambient_temp_c:
                return table[temp]
        raise ValueError(
            f"Ambient temperature {ambient_temp_c}°C exceeds maximum tabulated "
            f"{sorted_temps[-1]}°C for {insulation}"
        )

    def get_ca_ground(self, ground_temp_c: int, insulation: InsulationType) -> float:
        """Look up Table 4B2 ambient ground temperature rating factor (Method D, ref 20°C)."""
        table_key: Literal["pvc_70c", "xlpe_90c"] = (
            "xlpe_90c" if insulation == "xlpe_90c" else "pvc_70c"
        )
        table = self.ca_ground.get(table_key) or self.ca_ambient[table_key]
        if ground_temp_c in table:
            return table[ground_temp_c]
        sorted_temps = sorted(table)
        if ground_temp_c < sorted_temps[0]:
            return table[sorted_temps[0]]
        for temp in sorted_temps:
            if temp >= ground_temp_c:
                return table[temp]
        return table[sorted_temps[-1]]

    def get_cs(self, soil_resistivity_k_m_w: float) -> float:
        """Look up Table 4B3 soil thermal resistivity rating factor (Method D, ref 2.5 K·m/W)."""
        if not self.cs_soil_resistivity:
            return 1.0
        for key, factor in self.cs_soil_resistivity.items():
            if abs(key - soil_resistivity_k_m_w) < 1e-6:
                return factor
        sorted_res = sorted(self.cs_soil_resistivity)
        if soil_resistivity_k_m_w <= sorted_res[0]:
            return self.cs_soil_resistivity[sorted_res[0]]
        # Higher soil thermal resistivity = drier soil = lower Cs (step up conservatively)
        for res in sorted_res:
            if res >= soil_resistivity_k_m_w:
                return self.cs_soil_resistivity[res]
        return self.cs_soil_resistivity[sorted_res[-1]]

    def get_cg(
        self,
        grouping_count: int,
        arrangement: GroupingArrangement = "bunched_enclosed",
    ) -> tuple[float, bool]:
        """Look up Table 4C1 grouping factor (Item 1 or 4). Returns (cg, exceeded_table_max)."""
        if grouping_count < 1:
            raise ValueError(f"grouping_count must be >= 1, got {grouping_count}")
        table = (
            self.cg_grouping_perforated_tray
            if arrangement == "perforated_tray" and self.cg_grouping_perforated_tray
            else self.cg_grouping
        )
        if grouping_count in table:
            return table[grouping_count], False
        sorted_counts = sorted(table)
        for count in sorted_counts:
            if count >= grouping_count:
                return table[count], False
        return table[sorted_counts[-1]], True

    def get_ci(self, thermal_insulation_mm: int) -> float:
        """Look up Table 52.2 thermal insulation rating factor."""
        if thermal_insulation_mm < 0:
            raise ValueError(f"thermal_insulation_mm must be >= 0, got {thermal_insulation_mm}")
        if thermal_insulation_mm in self.ci_thermal_insulation:
            return self.ci_thermal_insulation[thermal_insulation_mm]
        sorted_lengths = sorted(self.ci_thermal_insulation)
        for length in sorted_lengths:
            if length >= thermal_insulation_mm:
                return self.ci_thermal_insulation[length]
        return self.ci_thermal_insulation[sorted_lengths[-1]]


class DeviceSpec(BaseModel):
    """BS 7671 Table 41.3 Zs_max and let-through I²t for one MCB/RCBO rating."""

    model_config = ConfigDict(extra="forbid")

    zs_max_ohm: float = Field(gt=0.0)
    i2t_a2s: float = Field(gt=0.0)


class DeviceStandards(BaseModel):
    """Validated BS 7671 protective device table (MCB B/C/D, MCCB, BS 88-2)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    u0_v: float
    cmin: float
    standard_ratings_a: list[int] = Field(min_length=1)
    mccb_ratings_a: list[int] = Field(default_factory=list)
    devices: dict[BreakerCurve, dict[int, DeviceSpec]]

    def get_device(self, curve: BreakerCurve, rating_a: int) -> DeviceSpec:
        """Return Zs_max and I²t for the requested breaker curve and rating."""
        curve_table = self.devices.get(curve)
        if curve_table is not None and rating_a in curve_table:
            return curve_table[rating_a]
        # Seamlessly promote >63A thermal-magnetic ratings onto MCCB table when available
        if rating_a > max(self.standard_ratings_a) and BreakerCurve.MCCB in self.devices:
            mccb_table = self.devices[BreakerCurve.MCCB]
            if rating_a in mccb_table:
                return mccb_table[rating_a]
        raise KeyError(f"Unsupported protective device rating: Type {curve.value} {rating_a}A")

    def select_rating(
        self,
        required_amps: float,
        min_rating_a: int | None = None,
        *,
        allow_mccb: bool = False,
    ) -> int:
        """Select smallest standard rating >= max(required_amps, min_rating_a)."""
        floor_a = max(required_amps, float(min_rating_a or 0))
        pool = list(self.standard_ratings_a)
        if allow_mccb and self.mccb_ratings_a:
            pool.extend(self.mccb_ratings_a)
        for rating in sorted(set(pool)):
            if float(rating) >= floor_a - 1e-9:
                return rating
        raise ValueError(
            f"Design current {required_amps:.2f} A exceeds largest standard device rating "
            f"({max(pool)} A)"
        )


class EacProfileSpec(BaseModel):
    """Edition-specific EAC / BS 7671 profile parameters."""

    model_config = ConfigDict(extra="forbid")

    standard_ref: str
    bathroom_socket_exclusion_m: float = Field(gt=0.0)
    rcd_socket_max_rating_a: int = Field(gt=0)


class SystemNominal(BaseModel):
    """Nominal Cyprus mains voltage and frequency parameters."""

    model_config = ConfigDict(extra="forbid")

    u0_v: float
    ul_v: float
    frequency_hz: float
    cmin: float


class AmbientDefaults(BaseModel):
    """Cyprus ambient temperature and conduit installation method defaults."""

    model_config = ConfigDict(extra="forbid")

    indoor_conduit_c: int
    roof_outdoor_c: int
    default_installation_method: InstallationMethod


class EarthingRules(BaseModel):
    """Cyprus TT default and TN-S / TN-C-S earthing rules."""

    model_config = ConfigDict(extra="forbid")

    default_system: EarthingSystem
    supported_systems: list[EarthingSystem]
    tt_touch_voltage_limit_v: float
    tt_electrode_stability_warning_ohm: float
    default_rcd_idn_ma: int
    default_ze_or_ra_ohm: dict[EarthingSystem, float]


class VoltageDropLimits(BaseModel):
    """BS 7671 Appendix 4 maximum permissible voltage drop percentages."""

    model_config = ConfigDict(extra="forbid")

    lighting: float
    power: float


class SupplyRules(BaseModel):
    """EAC 1-phase/3-phase, PV, CT metering, and substation escalation thresholds."""

    model_config = ConfigDict(extra="forbid")

    mandatory_three_phase_building_types: list[BuildingType]
    single_phase_allowed_building_types: list[BuildingType]
    pv_three_phase_threshold_kva: float
    single_phase_max_kva: float
    ct_metering_threshold_a_per_phase: float
    substation_warning_kva: float
    substation_blocker_kva: float
    phase_imbalance_target_pct: float


class SupplyTier(BaseModel):
    """Standard EAC supply breaker / kVA tier."""

    model_config = ConfigDict(extra="forbid")

    label: str
    amps: int = Field(gt=0)
    kva: float = Field(gt=0.0)


class SupplyTiers(BaseModel):
    """Single-phase and three-phase EAC supply tier schedules."""

    model_config = ConfigDict(extra="forbid")

    single_phase: list[SupplyTier] = Field(min_length=1)
    three_phase: list[SupplyTier] = Field(min_length=1)


class EacCyprusRules(BaseModel):
    """Validated Cyprus EAC rules table."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    default_profile: EacProfile
    profiles: dict[EacProfile, EacProfileSpec]
    system_nominal: SystemNominal
    ambient_defaults_c: AmbientDefaults
    earthing: EarthingRules
    voltage_drop_limits_pct: VoltageDropLimits
    supply_rules: SupplyRules
    supply_tiers: SupplyTiers


class DedicatedApplianceTemplate(BaseModel):
    """Template for a dedicated appliance circuit in a room."""

    model_config = ConfigDict(extra="forbid")

    key: str
    label: str
    category: CircuitCategory
    connected_w: float = Field(gt=0.0)
    diversity: float = Field(gt=0.0, le=1.0)
    power_factor: float = Field(gt=0.0, le=1.0)
    min_breaker_in_a: int = Field(gt=0)
    min_cable_mm2: float = Field(gt=0.0)
    curve: BreakerCurve
    is_three_phase: bool = False


class RoomTemplate(BaseModel):
    """Bilingual aliases and Cyprus electrical load template for a room type."""

    model_config = ConfigDict(extra="forbid")

    aliases_en: list[str]
    aliases_el: list[str]
    lighting_w_per_m2: float = Field(ge=0.0)
    min_lighting_points: int = Field(ge=0)
    lighting_zone: Literal["day", "night"]
    socket_count_default: int = Field(ge=0)
    socket_group: Literal["kitchen_utility", "general", "none"]
    has_split_ac: bool
    ac_electrical_w: float = Field(ge=0.0)
    is_wet_room: bool
    is_outdoor: bool
    dedicated_appliances: list[DedicatedApplianceTemplate] = Field(default_factory=list)


class CircuitDefaults(BaseModel):
    """Global residential circuit grouping defaults."""

    model_config = ConfigDict(extra="forbid")

    lighting_diversity: float
    lighting_power_factor: float
    lighting_circuit_max_connected_w: float
    socket_ring_max_area_m2: float
    kitchen_ring_connected_w: float
    kitchen_ring_diversity: float
    general_ring_connected_w: float
    general_ring_diversity: float
    socket_power_factor: float
    split_ac_diversity: float
    split_ac_power_factor: float
    vertical_drop_allowance_m: float


class RoomTemplatesStandards(BaseModel):
    """Validated bilingual EN/EL room templates table."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    circuit_defaults: CircuitDefaults
    rooms: dict[RoomType, RoomTemplate]

    def build_alias_lookup(self) -> dict[str, RoomType]:
        """Build deterministic Unicode-normalized EN/EL alias -> RoomType map."""
        lookup: dict[str, RoomType] = {}
        for room_type, template in self.rooms.items():
            for alias in [*template.aliases_en, *template.aliases_el]:
                lookup[normalize_label(alias)] = room_type
        return lookup


class CyprusBoqRates(BaseModel):
    """Validated Cyprus electrical contracting EUR unit rates table."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str
    standards_version: str
    source_reference: str
    currency: str = "EUR"
    vat_rate: float = Field(ge=0.0, le=0.5)
    wastage_factor: float = Field(ge=1.0, le=1.5)
    three_phase_cable_multiplier: float = Field(ge=1.0, le=3.0)
    cable_eur_per_m: dict[str, float]
    conduit_eur_per_m: dict[str, float]
    switchgear_eur: dict[str, float]
    accessories_eur: dict[str, float]
    per_point_eur: dict[str, float] = Field(default_factory=dict)
    builders_work_eur: dict[str, float] = Field(default_factory=dict)

    def get_cable_rate(self, size_mm2: float) -> float:
        """Return EUR/m rate for the closest standard cable size key."""
        key = f"{size_mm2:.1f}"
        if key in self.cable_eur_per_m:
            return self.cable_eur_per_m[key]
        # Fallback to nearest tabulated cable size
        numeric = {float(k): v for k, v in self.cable_eur_per_m.items()}
        nearest = min(numeric.keys(), key=lambda s: abs(s - size_mm2))
        return numeric[nearest]


class StandardsBundle(BaseModel):
    """All versioned BS 7671, EAC & Cyprus BOQ standards loaded and validated together."""

    model_config = ConfigDict(extra="forbid")

    cables: CableStandards
    devices: DeviceStandards
    eac_rules: EacCyprusRules
    room_templates: RoomTemplatesStandards
    boq_rates: CyprusBoqRates

    def versions_map(self) -> dict[str, str]:
        """Return provenance map of standards table names to versions."""
        return {
            "bs7671_cables": self.cables.standards_version,
            "bs7671_devices": self.devices.standards_version,
            "eac_cyprus_rules": self.eac_rules.standards_version,
            "room_templates": self.room_templates.standards_version,
            "cyprus_boq_rates": self.boq_rates.standards_version,
        }


_GREEK_HOMOGLYPHS = str.maketrans(
    {
        "\u00b5": "μ",
        "a": "α",
        "b": "β",
        "e": "ε",
        "i": "ι",
        "k": "κ",
        "m": "μ",
        "n": "ν",
        "o": "ο",
        "p": "ρ",
        "t": "τ",
        "v": "ν",
        "x": "χ",
        "y": "υ",
    }
)


def _fix_greek_word_homoglyphs(text: str) -> str:
    """Replace stray Latin lookalike letters inside Greek words (common in Cyprus CAD PDFs)."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch.isalpha():
            j = i + 1
            while j < n and text[j].isalpha():
                j += 1
            token = text[i:j]
            greek_cnt = sum(1 for c in token if "\u0370" <= c <= "\u03ff")
            if greek_cnt >= 2 and greek_cnt < len(token):
                token = token.translate(_GREEK_HOMOGLYPHS)
            out.append(token)
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def normalize_label(text: str) -> str:
    """Normalize EN/EL text via NFD accent stripping, Greek homoglyph fix & case folding."""
    decomposed = unicodedata.normalize("NFD", text.strip())
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    folded = _fix_greek_word_homoglyphs(without_marks.casefold())
    return " ".join(folded.split())


def resolve_standards_dir(standards_dir: Path | None = None) -> Path:
    """Resolve the standards/ directory from explicit arg, env var, or repo root."""
    if standards_dir is not None:
        return standards_dir

    env_dir = os.environ.get("CYELEC_STANDARDS_DIR")
    if env_dir:
        candidate = Path(env_dir)
        if candidate.is_dir():
            return candidate

    # Relative to source tree: src/cyelec/standards_loader.py -> repo root / standards
    repo_candidate = Path(__file__).resolve().parents[2] / "standards"
    if repo_candidate.is_dir():
        return repo_candidate

    cwd_candidate = Path.cwd() / "standards"
    if cwd_candidate.is_dir():
        return cwd_candidate

    raise FileNotFoundError(
        "Could not locate standards/ directory. Pass standards_dir explicitly or set "
        "CYELEC_STANDARDS_DIR."
    )


def _read_yaml(path: Path) -> object:
    if not path.is_file():
        raise FileNotFoundError(f"Missing standards table: {path}")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with path.open("r", encoding="utf-8") as fh:
        return yaml.load(fh, Loader=loader)  # nosec B506


@lru_cache(maxsize=8)
def _load_standards_cached(resolved_root: str) -> StandardsBundle:
    root = Path(resolved_root)
    cables = CableStandards.model_validate(_read_yaml(root / "bs7671_cables.yaml"))
    devices = DeviceStandards.model_validate(_read_yaml(root / "bs7671_devices.yaml"))
    eac_rules = EacCyprusRules.model_validate(_read_yaml(root / "eac_cyprus_rules.yaml"))
    room_templates = RoomTemplatesStandards.model_validate(_read_yaml(root / "room_templates.yaml"))
    boq_rates = CyprusBoqRates.model_validate(_read_yaml(root / "cyprus_boq_rates.yaml"))
    return StandardsBundle(
        cables=cables,
        devices=devices,
        eac_rules=eac_rules,
        room_templates=room_templates,
        boq_rates=boq_rates,
    )


def clear_standards_cache() -> None:
    """Clear the cached standards bundle (useful when overriding tables in tests)."""
    _load_standards_cached.cache_clear()


def load_standards(standards_dir: Path | None = None) -> StandardsBundle:
    """Load and strictly validate all BS 7671, Cyprus EAC & BOQ YAML tables (cached)."""
    root = resolve_standards_dir(standards_dir).resolve()
    return _load_standards_cached(str(root))
