"""Electricity Authority of Cyprus (EAC) supply selection and compliance escalation solver."""

from __future__ import annotations

import math
from typing import Literal

from cyelec.models.building import BuildingModel, BuildingType, RoomType
from cyelec.models.electrical import (
    CircuitCategory,
    EacComplianceResult,
    EacMeterBankEntry,
    EacMultiMeterBankSummary,
    EacProfile,
    EarthingSystem,
    PhaseBalanceResult,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
    SolvedCircuit,
    SolvedSubMain,
)
from cyelec.standards_loader import StandardsBundle, SupplyTier

_COMMERCIAL_TARIFF_TYPES: frozenset[BuildingType] = frozenset(
    {BuildingType.OFFICE, BuildingType.SHOP}
)
_INDUSTRIAL_TARIFF_TYPES: frozenset[BuildingType] = frozenset(
    {BuildingType.INDUSTRIAL, BuildingType.WORKSHOP}
)
_IEC_DIN_INCOMER_RATINGS_A: tuple[int, ...] = (40, 63, 80, 100, 125, 160, 200, 250, 400)
_EAC_BS88_CUTOUT_RATINGS_A: tuple[int, ...] = (32, 40, 63, 80, 100, 125, 160, 200, 250, 400)


def iec_din_incomer_rating_a(supply_breaker_a: int) -> int:
    """Return standard IEC 60947-3 / IEC 61008-1 consumer main isolator & RCCB rating (>= supply).

    Cyprus EAC cutout tiers include 3x60A, whereas standard IEC DIN-rail switch-disconnectors
    and 100 mA Type-S RCCBs are rated 40/63/80/100 A (never 60 A).
    """
    return next((r for r in _IEC_DIN_INCOMER_RATINGS_A if r >= supply_breaker_a), 400)


def eac_cutout_fuse_rating_a(supply_breaker_a: int) -> int:
    """Return actual EAC sealed service cut-out BS 88-2 gG fuse rating matching the supply tier."""
    return next((r for r in _EAC_BS88_CUTOUT_RATINGS_A if r >= supply_breaker_a), 400)


def suggested_eac_tariff(
    btype: BuildingType,
    *,
    ct_metering: bool = False,
    diversified_kva: float = 0.0,
    main_breaker_a: int = 60,
    supply_phases: int = 3,
) -> str:
    """Return official March 2026 EAC (ΑΗΚ) LV tariff code & bilingual description.

    Per EAC Commercial & Industrial Use Tariffs (20/03/2026):
      - Code 01: Domestic Use (or Code 08 Vulnerable / Code 56 Thermal Storage)
      - Code 10: Commercial Use <= 70 kVA (up to 3x100A direct metering)
      - Code 20: Industrial Use <= 70 kVA (factories, workshops)
      - Code 30: Monthly LV Commercial & Industrial > 70 kVA (> 3x100A CT metering)
    """
    is_commercial = btype in _COMMERCIAL_TARIFF_TYPES
    is_industrial = btype in _INDUSTRIAL_TARIFF_TYPES
    if btype == BuildingType.APARTMENT_BLOCK:
        return (
            "Code 01 / 10 — Communal Landlord Supply (M-COM) + Separate Domestic Flat Meters "
            "(Code 01) / Κοινόχρηστη Παροχή (M-COM) + Ανεξάρτητοι Μετρητές Διαμερισμάτων"
        )
    if is_commercial or is_industrial:
        over_70kva = (
            ct_metering or main_breaker_a > 100 or (supply_phases == 3 and diversified_kva > 70.0)
        )
        if over_70kva:
            return (
                "Code 30 — Monthly LV Commercial & Industrial (>70 kVA) / "
                "Μηνιαία Εμπορική & Βιομηχανική ΧΤ (>70 kVA)"
            )
        if is_industrial:
            return "Code 20 — Industrial Use (≤70 kVA) / Βιομηχανική Διατίμηση (≤70 kVA)"
        return "Code 10 — Commercial Use (≤70 kVA) / Εμπορική Διατίμηση (≤70 kVA)"
    return "Code 01 — Domestic Use / Οικιακή Διατίμηση"


def eac_main_feeder_spec(
    main_breaker_a: int,
    supply_phases: int,
    *,
    ct_metering: bool = False,
) -> tuple[str, str]:
    """Return official (HMY_58_wiring_code, feeder_spec) consistent across SLD, E-204 & Form 58.

    - Direct-metered <=100A: HMY Code C (PVC insulated 6181Y meter tails in non-metallic conduit).
    - CT-metered >100A: HMY Code G (armoured Cu XLPE/SWA sized for 125A/160-200A/250-400A).
    """
    cores = 4 if supply_phases == 3 else 2
    if ct_metering or main_breaker_a > 100:
        if main_breaker_a >= 250:
            return (
                "G",
                f"4×150 mm² Cu XLPE/SWA + 70 mm² Cu PE (EAC CT Metering {main_breaker_a}A 3P)",
            )
        if main_breaker_a >= 160:
            return (
                "G",
                f"4×95 mm² Cu XLPE/SWA + 50 mm² Cu PE (EAC CT Metering {main_breaker_a}A 3P)",
            )
        return (
            "G",
            f"4×70 mm² Cu XLPE/SWA + 35 mm² Cu PE (EAC CT Metering {main_breaker_a}A 3P)",
        )
    if main_breaker_a >= 100:
        return (
            "C",
            f"{cores}×35 mm² Cu PVC Meter Tails (6181Y) in Conduit + 16 mm² Cu PE",
        )
    if main_breaker_a >= 80:
        return (
            "C",
            f"{cores}×25 mm² Cu PVC Meter Tails (6181Y) in Conduit + 16 mm² Cu PE",
        )
    return (
        "C",
        f"{cores}×16 mm² Cu PVC Meter Tails (6181Y) in Conduit + 16 mm² Cu PE",
    )


def is_armoured_swa_circuit(
    category: CircuitCategory,
    description: str,
    cable_mm2: float,
) -> bool:
    """Return True when a final circuit uses XLPE/SWA armoured cable (HMY Code G & BOQ parity)."""
    if cable_mm2 >= 16.0:
        return True
    desc_l = description.lower()
    is_outdoor = any(
        tok in desc_l
        for tok in (
            "external",
            "garden",
            "facade",
            "gate",
            "barrier",
            "ev charger",
            "ev-ready",
            "db-ev",
            "pool",
            "outdoor",
        )
    )
    armoured_cats = (
        CircuitCategory.GATE_GARAGE,
        CircuitCategory.EV_CHARGER,
        CircuitCategory.POOL,
    )
    return bool((is_outdoor or category in armoured_cats) and cable_mm2 >= 4.0)


def hmy_circuit_wiring_code(
    category: CircuitCategory,
    description: str,
    cable_mm2: float,
) -> str:
    """Return official HMY 58.18-1 Table A wiring code (C / F / G) matching BOQ cable type."""
    if is_armoured_swa_circuit(category, description, cable_mm2):
        return "G"
    desc_l = description.lower()
    if any(
        tok in desc_l
        for tok in ("external", "garden", "facade", "gate", "barrier", "pool", "outdoor")
    ) or category in (CircuitCategory.GATE_GARAGE, CircuitCategory.POOL):
        return "F"
    return "C"


def _select_supply_tier(
    tiers: list[SupplyTier], demand_a: float
) -> tuple[SupplyTier, bool, SupplyTier | None]:
    ordered = sorted(tiers, key=lambda t: t.amps)
    for idx, tier in enumerate(ordered):
        if float(tier.amps) >= demand_a - 1e-9:
            next_tier = ordered[idx + 1] if idx + 1 < len(ordered) else None
            return tier, False, next_tier
    return ordered[-1], True, None


def _append_ipf_afdd_and_communal_flags(
    *,
    building: BuildingModel,
    active_profile: EacProfile,
    ct_metering_required: bool,
    prospective_fault_current_ka: float | None,
    substation_warning: bool,
    substation_consultation_required: bool,
    total_diversified_kva: float,
    flags: list[ReviewFlag],
    residential_brief: ResidentialSystemsBrief | None = None,
    circuits: list[SolvedCircuit] | None = None,
    rcd_socket_max_rating_a: int = 20,
) -> None:
    """Append BS 7671 Ipf breaking capacity, AFDD, socket RCD, substation & communal flags."""
    # Prospective Fault Current (Ipf) Breaking Capacity Check (BS 7671 Reg 434.5.1)
    is_commercial = building.building_type in (
        BuildingType.OFFICE,
        BuildingType.SHOP,
        BuildingType.WORKSHOP,
        BuildingType.INDUSTRIAL,
    )
    eff_ipf_ka = (
        prospective_fault_current_ka
        if prospective_fault_current_ka is not None
        else (10.0 if (ct_metering_required or is_commercial) else 6.0)
    )
    if eff_ipf_ka > 10.0:
        flags.append(
            ReviewFlag(
                code="BS7671_IPF_EXCEEDS_10KA",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                regulation_ref="BS 7671 Reg 434.5.1",
                message=(
                    f"Prospective fault current Ipf={eff_ipf_ka:.1f} kA exceeds standard 10 kA "
                    "MCB/RCBO breaking capacity; specify MCCB / BS 88 HRC back-up protection."
                ),
            )
        )
    elif eff_ipf_ka > 6.0 or ct_metering_required:
        flags.append(
            ReviewFlag(
                code="BS7671_IPF_10KA_SWITCHGEAR_REQUIRED",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                regulation_ref="BS 7671 Reg 434.5.1 (BS EN 60898 / 61009)",
                message=(
                    f"Site Ipf={eff_ipf_ka:.1f} kA (>6 kA domestic rating): specify minimum "
                    "10 kA breaking-capacity MCB/RCBO switchgear throughout MDB/sub-boards."
                ),
            )
        )

    # BS 7671 Reg 411.3.3: 30 mA RCD protection mandatory on socket circuits up to profile limit
    # (<=20 A on 17th+A3 statutory Cyprus profile; <=32 A on 18th+A2 / 18th+A3 profiles).
    for c in circuits or []:
        if c.spec.category not in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL):
            continue
        if (
            c.breaker_in_a <= rcd_socket_max_rating_a
            and (not c.spec.rcd_protected or (c.spec.rcd_idn_ma or 999) > 30)
        ):
            flags.append(
                ReviewFlag(
                    code="BS7671_SOCKET_RCD_REQUIRED",
                    severity=ReviewSeverity.BLOCKER,
                    category="bs7671",
                    circuit_id=c.spec.circuit_id,
                    regulation_ref="BS 7671 Reg 411.3.3",
                    message=(
                        f"Socket circuit {c.spec.circuit_id} ({c.breaker_in_a} A <= "
                        f"{rcd_socket_max_rating_a} A under {active_profile.value}) lacks "
                        "mandatory 30 mA additional RCD protection."
                    ),
                )
            )

    # BS 7671:2018+A2/A3 Reg 421.1.7 AFDD requirement (mandatory in HRRBs >=18 m)
    has_sleeping = any(
        r.normalized_type in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM) for r in building.rooms
    )
    is_18th = active_profile in (EacProfile.EAC_18TH_A2, EacProfile.EAC_18TH_A3)
    bldg_h_m = residential_brief.building_height_m if residential_brief is not None else 0.0
    if is_18th and has_sleeping and bldg_h_m >= 18.0:
        flags.append(
            ReviewFlag(
                code="BS7671_AFDD_MANDATORY_HRRB",
                severity=ReviewSeverity.WARNING,
                category="bs7671",
                regulation_ref="BS 7671:2018+A2/A3 Reg 421.1.7",
                message=(
                    f"Higher-Risk Residential Building (H={bldg_h_m:.1f} m >= 18.0 m) with "
                    "sleeping accommodation: AFDDs (BS EN 62606) are MANDATORY on all single-phase "
                    "AC final socket circuits <=32 A."
                ),
                requires_etek_signoff=True,
            )
        )
    elif is_18th and has_sleeping:
        flags.append(
            ReviewFlag(
                code="BS7671_AFDD_ADVISORY_421_1_7",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671:2018+A2/A3 Reg 421.1.7",
                message=(
                    "Sleeping accommodation detected under 18th Ed. profile: AFDDs are mandatory "
                    "on AC socket final circuits in HRRBs (>=18 m), HMOs, and care homes, and "
                    "recommended for residential bedroom socket circuits."
                ),
                requires_etek_signoff=False,
            )
        )

    if substation_consultation_required:
        flags.append(
            ReviewFlag(
                code="EAC_SUBSTATION_CONSULTATION_BLOCKER",
                severity=ReviewSeverity.BLOCKER,
                category="eac",
                regulation_ref="EAC Distribution Network Planning (>=150 kVA)",
                message=(
                    f"Diversified demand {total_diversified_kva:.1f} kVA >= 150 kVA; "
                    "formal EAC substation consultation and dedicated MV/LV transformer room "
                    "design approval are mandatory prior to plan submission."
                ),
            )
        )
    elif substation_warning:
        flags.append(
            ReviewFlag(
                code="EAC_SUBSTATION_WARNING",
                severity=ReviewSeverity.WARNING,
                category="eac",
                regulation_ref="EAC Distribution Network Planning (>=100 kVA)",
                message=(
                    f"Diversified demand {total_diversified_kva:.1f} kVA >= 100 kVA; "
                    "early EAC network capacity inquiry and potential substation "
                    "allocation advised."
                ),
            )
        )

    room_types_present = {r.normalized_type for r in building.rooms}
    if building.building_type == BuildingType.APARTMENT_BLOCK:
        flags.append(
            ReviewFlag(
                code="EAC_MULTI_UNIT_CENTRAL_METER_BANK",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC (ΑΗΚ) Multi-Unit Metering Rules & Κ.Δ.Π. 168/2017",
                message=(
                    "Multi-unit residential building: provide dedicated EAC Central Meter Room / "
                    "Cabinet with separate individual apartment meters (M-101..M-N) in parallel "
                    "with the dedicated 3-phase Landlord / Communal meter (M-COM -> DB-COM)."
                ),
                requires_etek_signoff=False,
            )
        )
    if RoomType.METER_ROOM in room_types_present:
        flags.append(
            ReviewFlag(
                code="EAC_METER_ROOM_DRY_SEPARATION",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC (ΑΗΚ) Meter Room & Switchroom Clearance Specification",
                message=(
                    "Dedicated EAC Meter / LV Switchroom detected: maintain minimum 1.0 m clear "
                    "working space in front of meters/switchgear and strictly prohibit water, "
                    "drainage, or HVAC pipes inside the meter room."
                ),
                requires_etek_signoff=False,
            )
        )
    if RoomType.LIFT_SHAFT in room_types_present:
        flags.append(
            ReviewFlag(
                code="EN81_20_LIFT_INDEPENDENT_CIRCUITS",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="EN 81-20:2020 Cl. 5.2.1.4 & 5.4.10 / BS 5839-1",
                message=(
                    "Passenger lift electrical package provisioned: 3P lockable Type D feeder "
                    "(Q-LIFT) plus independent 1P shaft lighting & pit/car-top 13A socket "
                    "circuit, independent 1P car lighting/alarm circuit, and shaft smoke recall."
                ),
                requires_etek_signoff=False,
            )
        )
    if room_types_present & {RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE}:
        flags.append(
            ReviewFlag(
                code="EPBD_EV_PARKING_AND_EN12464_2",
                severity=ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="EU EPBD (2024/1275) / BS 7671 Sec. 722 / EN 12464-2 (75 lx)",
                message=(
                    "Parking / garage area detected: provisioned IP65/IK08 vapour-proof 75 lx "
                    "lighting with PIR control, BS 5266-1 emergency lighting & exit signs, "
                    "vehicular barrier/shutter circuit, and EV-ready dynamic load-managed DB-EV."
                ),
                requires_etek_signoff=False,
            )
        )


def _apartment_coincidence_factor(flat_count: int) -> float:
    """Return IEC 60364 / Cyprus EAC residential apartment block simultaneity factor ks(N)."""
    if flat_count <= 1:
        return 1.0
    if flat_count == 2:
        return 0.90
    if flat_count == 3:
        return 0.80
    if flat_count == 4:
        return 0.72
    if flat_count <= 6:
        return 0.65
    if flat_count <= 9:
        return 0.58
    if flat_count <= 14:
        return 0.52
    if flat_count <= 19:
        return 0.48
    return 0.42


def _parse_apartment_flat_tier(tier_code: str) -> tuple[Literal[1, 3], int, float, str]:
    """Parse Cyprus flat supply tier ('1x40A', '3x30A', '3x40A') into (phases, amps, kva, label)."""
    key = tier_code.strip().lower()
    if key == "1x40a":
        return 1, 40, 9.2, "1x40A (9.2 kVA)"
    if key == "3x40a":
        return 3, 40, 27.7, "3x40A (27.7 kVA)"
    return 3, 30, 20.8, "3x30A (20.8 kVA)"


def _compute_peak_phase_a_for_subset(
    subset: list[SolvedCircuit],
    *,
    phase_balance: PhaseBalanceResult | None,
    ul_v: float,
    seasonal_offset_kva: float,
) -> float:
    """Return worst-case per-phase current (A) for a circuit subset with seasonal offset."""
    if not subset:
        return 0.0
    if phase_balance is not None:
        summer_a = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
        winter_a = {"L1": 0.0, "L2": 0.0, "L3": 0.0}
        for circ in subset:
            ib = circ.spec.design_current_ib_a
            ph = phase_balance.assignments.get(circ.spec.circuit_id)
            targets = (
                ("L1", "L2", "L3")
                if circ.spec.is_three_phase
                else ((ph.value,) if ph is not None and ph.value in summer_a else ("L1",))
            )
            for pk in targets:
                if seasonal_offset_kva > 0.0:
                    if circ.spec.category != CircuitCategory.SPACE_HEATING:
                        summer_a[pk] += ib
                    if circ.spec.category != CircuitCategory.SPLIT_AC:
                        winter_a[pk] += ib
                else:
                    summer_a[pk] += ib
        return round(
            max(*summer_a.values(), *winter_a.values())
            if seasonal_offset_kva > 0.0
            else max(summer_a.values()),
            2,
        )
    raw_kva = sum(c.spec.diversified_load_w / (1000.0 * c.spec.power_factor) for c in subset)
    net_kva = max(0.0, raw_kva - seasonal_offset_kva)
    return round((net_kva * 1000.0) / (math.sqrt(3.0) * ul_v), 2)


def _build_apartment_meter_bank(
    *,
    building: BuildingModel,
    circuits: list[SolvedCircuit],
    sub_mains: list[SolvedSubMain] | None,
    brief: ResidentialSystemsBrief,
    communal_tier: SupplyTier,
    communal_div_kva: float,
    communal_ct: bool,
    flat_div_kva_modeled: float,
    pv_kva: float,
    ul_v: float,
) -> tuple[EacMultiMeterBankSummary, list[ReviewFlag]]:
    """Construct Cyprus EAC independent central meter bank (M-COM + M-101..M-10N)."""
    flat_phases, flat_amps, flat_tier_kva, flat_tier_lbl = _parse_apartment_flat_tier(
        brief.apartment_supply_tier
    )
    flat_count = max(1, brief.apartment_count)
    ks = _apartment_coincidence_factor(flat_count)

    sm_by_board = {sm.board_id: sm for sm in (sub_mains or [])}
    com_sm = sm_by_board.get("DB-COM")
    com_cable_spec = (
        f"{com_sm.cable_mm2:g}/{com_sm.cpc_mm2:g} mm² Cu ({com_sm.length_m:g}m)"
        if com_sm is not None
        else eac_main_feeder_spec(communal_tier.amps, 3, ct_metering=communal_ct)[1]
    )

    flat_sms = [
        sm
        for sm in (sub_mains or [])
        if sm.board_id not in ("DB-COM", "DB-EV", "DB-POOL", "DB-EPS", "DB-ROOF")
    ]
    n_modeled_flats = max(1, len(flat_sms))
    per_flat_div_kva = (
        round(min(flat_div_kva_modeled / n_modeled_flats, flat_tier_kva), 2)
        if flat_div_kva_modeled > 0.0
        else round(flat_tier_kva * 0.65, 2)
    )
    coincident_flats_kva = flat_count * per_flat_div_kva * ks
    building_coinc_kva = round(communal_div_kva + coincident_flats_kva, 2)
    busbar_demand_a = (building_coinc_kva * 1000.0) / (math.sqrt(3.0) * ul_v)
    busbar_rating_a = next(
        (r for r in (160, 250, 400, 630, 800) if r >= busbar_demand_a * 1.15),
        800,
    )

    entries: list[EacMeterBankEntry] = [
        EacMeterBankEntry(
            meter_id="M-COM",
            service_role="communal_landlord",
            target_board_id="DB-COM",
            supply_tier=communal_tier.label,
            breaker_in_a=communal_tier.amps,
            supply_phases=3,
            diversified_kva=round(communal_div_kva, 2),
            ct_metering=communal_ct,
            submain_cable_spec=com_cable_spec,
        )
    ]
    default_flat_cable = (
        f"{flat_sms[0].cable_mm2:g}/{flat_sms[0].cpc_mm2:g} mm² Cu ({flat_sms[0].length_m:g}m)"
        if flat_sms
        else ("10/10 mm² Cu (18m)" if flat_phases == 3 else "10/10 mm² Cu 1P (18m)")
    )
    for idx in range(flat_count):
        if idx < len(flat_sms):
            sm_f = flat_sms[idx]
            mid = sm_f.eac_meter_id or f"M-{101 + idx}"
            target_bid = sm_f.board_id
            c_spec = f"{sm_f.cable_mm2:g}/{sm_f.cpc_mm2:g} mm² Cu ({sm_f.length_m:g}m)"
            f_kva = round(min(sm_f.diversified_kva, flat_tier_kva), 2)
        else:
            mid = f"M-{101 + idx}"
            target_bid = f"DB-F{101 + idx}"
            c_spec = default_flat_cable
            f_kva = per_flat_div_kva
        entries.append(
            EacMeterBankEntry(
                meter_id=mid,
                service_role="residential_flat",
                target_board_id=target_bid,
                supply_tier=flat_tier_lbl,
                breaker_in_a=flat_amps,
                supply_phases=flat_phases,
                diversified_kva=f_kva,
                ct_metering=False,
                submain_cable_spec=c_spec,
            )
        )

    pv_meter = "M-COM" if pv_kva > 0.0 else None
    bank = EacMultiMeterBankSummary(
        meter_room_board_id=building.db_anchor.id,
        communal_meter_id="M-COM",
        communal_supply_tier=communal_tier.label,
        communal_breaker_in_a=communal_tier.amps,
        communal_diversified_kva=round(communal_div_kva, 2),
        communal_ct_metering=communal_ct,
        flat_count=flat_count,
        flat_supply_tier=flat_tier_lbl,
        flat_coincidence_factor=ks,
        building_coincident_demand_kva=building_coinc_kva,
        incoming_busbar_rating_a=busbar_rating_a,
        pv_tied_meter_id=pv_meter,
        entries=entries,
    )
    extra_flags: list[ReviewFlag] = [
        ReviewFlag(
            code="EAC_INDEPENDENT_FLAT_METERING_TOPOLOGY",
            severity=ReviewSeverity.INFO,
            category="eac",
            regulation_ref="Cyprus EAC Multi-Unit Metering Specification & BS 7671 Sec. 314",
            message=(
                f"EAC Central Meter Bank ({building.db_anchor.id}, {busbar_rating_a}A Cu busbar "
                f"chamber): Communal Landlord Meter M-COM sized independently at "
                f"{communal_tier.label} ({communal_div_kva:.2f} kVA, "
                f"{'CT metering' if communal_ct else 'direct-metered'}); "
                f"{flat_count} independent flat EAC meters M-101..M-{100 + flat_count} "
                f"({flat_tier_lbl} each, ks={ks:.2f}) feed each flat DB directly — "
                f"whole-building coincident demand {building_coinc_kva:.2f} kVA."
            ),
            requires_etek_signoff=False,
        )
    ]
    if pv_kva > 0.0:
        extra_flags.append(
            ReviewFlag(
                code="EAC_APT_PV_COMMUNAL_METER_TIE",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC 2026 RES Annex 1 (Communal RES Own Consumption)",
                message=(
                    f"Apartment block PV ({pv_kva:.1f} kVA) is tied strictly to Communal Meter "
                    "M-COM / DB-COM (never to a shared landlord+flat busbar). Separate per-flat "
                    "rooftop PV arrays require individual bidirectional meters on M-101..M-10N."
                ),
                requires_etek_signoff=False,
            )
        )
    return bank, extra_flags


def evaluate_eac_compliance(
    building: BuildingModel,
    circuits: list[SolvedCircuit],
    standards: StandardsBundle,
    *,
    eac_profile: EacProfile | None = None,
    phase_balance: PhaseBalanceResult | None = None,
    pv_capacity_kva_override: float | None = None,
    prospective_fault_current_ka: float | None = None,
    min_supply_headroom_pct: float = 0.0,
    min_main_breaker_a: int | None = None,
    earthing_system: EarthingSystem | None = None,
    residential_brief: ResidentialSystemsBrief | None = None,
    sub_mains: list[SolvedSubMain] | None = None,
) -> EacComplianceResult:
    """Evaluate Cyprus EAC 1P/3P supply rules, tiering, CT metering, and BS 7671 checks."""
    eac_rules = standards.eac_rules
    active_profile = eac_profile or eac_rules.default_profile
    profile_spec = eac_rules.profiles[active_profile]
    supply_rules = eac_rules.supply_rules

    pv_kva = (
        pv_capacity_kva_override
        if pv_capacity_kva_override is not None
        else building.pv_capacity_kva
    )

    total_connected_kva = sum(
        c.spec.connected_load_w / (1000.0 * c.spec.power_factor) for c in circuits
    )
    raw_diversified_kva = sum(
        c.spec.diversified_load_w / (1000.0 * c.spec.power_factor) for c in circuits
    )
    # BS 7671 / EAC Cyprus seasonal non-coincidence: summer Split A/C cooling and winter
    # electric space heating (Θέρμανση) do not operate simultaneously; governing HVAC peak
    # is max(cooling, heating).
    ac_div_kva = sum(
        c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
        for c in circuits
        if c.spec.category == CircuitCategory.SPLIT_AC
    )
    heat_div_kva = sum(
        c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
        for c in circuits
        if c.spec.category == CircuitCategory.SPACE_HEATING
    )
    seasonal_offset_kva = min(ac_div_kva, heat_div_kva)
    total_diversified_kva = max(0.0, raw_diversified_kva - seasonal_offset_kva)

    three_phase_reasons: list[str] = []
    if building.building_type in supply_rules.mandatory_three_phase_building_types:
        three_phase_reasons.append(
            f"Building type '{building.building_type.value}' requires 3-phase "
            "supply under EAC rules."
        )
    if pv_kva > supply_rules.pv_three_phase_threshold_kva:
        three_phase_reasons.append(
            f"PV generation capacity ({pv_kva:.2f} kVA) exceeds EAC single-phase limit "
            f"({supply_rules.pv_three_phase_threshold_kva:.1f} kVA)."
        )
    if total_diversified_kva > supply_rules.single_phase_max_kva:
        three_phase_reasons.append(
            f"Diversified demand ({total_diversified_kva:.2f} kVA) exceeds EAC single-phase "
            f"maximum ({supply_rules.single_phase_max_kva:.1f} kVA)."
        )
    if any(c.spec.is_three_phase for c in circuits):
        three_phase_reasons.append("Installation includes one or more 3-phase final circuits.")

    mandatory_three_phase = len(three_phase_reasons) > 0
    supply_phases: Literal[1, 3] = 3 if mandatory_three_phase else 1

    tier_table = (
        eac_rules.supply_tiers.three_phase
        if supply_phases == 3
        else eac_rules.supply_tiers.single_phase
    )

    # Cyprus Multi-Unit Apartment Block: size Landlord Communal Meter (M-COM) strictly from
    # communal circuits (DB-COM / DB-EV) rather than lumping independently metered flats!
    is_apt_block = building.building_type == BuildingType.APARTMENT_BLOCK
    communal_circuits = (
        [c for c in circuits if c.spec.board_id in ("DB-COM", "DB-EV", building.db_anchor.id)]
        if is_apt_block
        else []
    )
    use_meter_bank_sizing = (
        is_apt_block
        and bool(communal_circuits)
        and (len(communal_circuits) < len(circuits) or bool(sub_mains))
    )

    if use_meter_bank_sizing:
        com_ac_kva = sum(
            c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
            for c in communal_circuits
            if c.spec.category == CircuitCategory.SPLIT_AC
        )
        com_heat_kva = sum(
            c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
            for c in communal_circuits
            if c.spec.category == CircuitCategory.SPACE_HEATING
        )
        com_seasonal = min(com_ac_kva, com_heat_kva)
        com_raw_kva = sum(
            c.spec.diversified_load_w / (1000.0 * c.spec.power_factor) for c in communal_circuits
        )
        communal_div_kva = max(0.0, com_raw_kva - com_seasonal)
        max_phase_demand_a = _compute_peak_phase_a_for_subset(
            communal_circuits,
            phase_balance=phase_balance,
            ul_v=eac_rules.system_nominal.ul_v,
            seasonal_offset_kva=com_seasonal,
        )
    elif supply_phases == 3:
        communal_div_kva = total_diversified_kva
        if phase_balance is not None:
            if seasonal_offset_kva > 0.0:
                max_phase_demand_a = _compute_peak_phase_a_for_subset(
                    circuits,
                    phase_balance=phase_balance,
                    ul_v=eac_rules.system_nominal.ul_v,
                    seasonal_offset_kva=seasonal_offset_kva,
                )
            else:
                max_phase_demand_a = phase_balance.max_phase_current_a
        else:
            max_phase_demand_a = (total_diversified_kva * 1000.0) / (
                math.sqrt(3.0) * eac_rules.system_nominal.ul_v
            )
    else:
        communal_div_kva = total_diversified_kva
        ac_ib = sum(
            c.spec.design_current_ib_a
            for c in circuits
            if c.spec.category == CircuitCategory.SPLIT_AC
        )
        heat_ib = sum(
            c.spec.design_current_ib_a
            for c in circuits
            if c.spec.category == CircuitCategory.SPACE_HEATING
        )
        max_phase_demand_a = max(
            0.0, sum(c.spec.design_current_ib_a for c in circuits) - min(ac_ib, heat_ib)
        )

    raw_tier, _, _ = _select_supply_tier(tier_table, max_phase_demand_a)
    sizing_demand_a = max_phase_demand_a
    if min_supply_headroom_pct > 0.0:
        sizing_demand_a = max_phase_demand_a / max(1.0 - (min_supply_headroom_pct / 100.0), 0.5)
    if min_main_breaker_a is not None:
        sizing_demand_a = max(sizing_demand_a, float(min_main_breaker_a))

    selected_tier, exceeded_max_tier, next_tier = _select_supply_tier(tier_table, sizing_demand_a)
    utilization_pct = round((max_phase_demand_a / max(float(selected_tier.amps), 1.0)) * 100.0, 1)

    ct_metering_required = (
        max(max_phase_demand_a, float(selected_tier.amps if min_main_breaker_a else 0.0))
        > supply_rules.ct_metering_threshold_a_per_phase
    )

    eac_meter_bank: EacMultiMeterBankSummary | None = None
    meter_bank_flags: list[ReviewFlag] = []
    if is_apt_block:
        flat_circuits = [c for c in circuits if c not in communal_circuits]
        fl_ac_kva = sum(
            c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
            for c in flat_circuits
            if c.spec.category == CircuitCategory.SPLIT_AC
        )
        fl_heat_kva = sum(
            c.spec.diversified_load_w / (1000.0 * c.spec.power_factor)
            for c in flat_circuits
            if c.spec.category == CircuitCategory.SPACE_HEATING
        )
        flat_div_modeled = max(
            0.0,
            sum(c.spec.diversified_load_w / (1000.0 * c.spec.power_factor) for c in flat_circuits)
            - min(fl_ac_kva, fl_heat_kva),
        )
        eac_meter_bank, meter_bank_flags = _build_apartment_meter_bank(
            building=building,
            circuits=circuits,
            sub_mains=sub_mains,
            brief=residential_brief or ResidentialSystemsBrief(),
            communal_tier=selected_tier,
            communal_div_kva=communal_div_kva,
            communal_ct=ct_metering_required,
            flat_div_kva_modeled=flat_div_modeled,
            pv_kva=pv_kva,
            ul_v=eac_rules.system_nominal.ul_v,
        )

    substation_eval_kva = (
        max(total_diversified_kva, eac_meter_bank.building_coincident_demand_kva)
        if eac_meter_bank is not None
        else total_diversified_kva
    )
    substation_warning = substation_eval_kva >= supply_rules.substation_warning_kva
    substation_consultation_required = substation_eval_kva >= supply_rules.substation_blocker_kva

    flags: list[ReviewFlag] = [
        ReviewFlag(
            code="EAC_PROFILE_ACTIVE",
            severity=ReviewSeverity.INFO,
            category="eac",
            regulation_ref=profile_spec.standard_ref,
            message=(
                f"Active Cyprus EAC profile: {active_profile.value} "
                f"(bathroom socket exclusion {profile_spec.bathroom_socket_exclusion_m:.1f} m; "
                f"recommended supply {selected_tier.label}, utilization {utilization_pct:.1f}%)."
            ),
            requires_etek_signoff=False,
        )
    ]
    flags.extend(meter_bank_flags)
    if seasonal_offset_kva > 0.0:
        flags.append(
            ReviewFlag(
                code="SEASONAL_HVAC_NON_COINCIDENCE",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="BS 7671 / IET On-Site Guide App. A (Seasonal Non-Coincidence)",
                message=(
                    f"Summer cooling ({ac_div_kva:.2f} kVA) and winter space heating "
                    f"({heat_div_kva:.2f} kVA) treated as seasonally non-coincident; "
                    f"governing peak demand excludes {seasonal_offset_kva:.2f} kVA overlap."
                ),
                requires_etek_signoff=False,
            )
        )

    if selected_tier.amps > raw_tier.amps and (
        min_supply_headroom_pct > 0.0 or min_main_breaker_a is not None
    ):
        flags.append(
            ReviewFlag(
                code="EAC_SUPPLY_HEADROOM_UPGRADED",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC Standard LV Supply Tiers / Future-Ready Margin",
                message=(
                    f"Supply tier upgraded from {raw_tier.label} to {selected_tier.label} "
                    f"(utilization {utilization_pct:.1f}%) per engineer headroom/breaker setting."
                ),
                requires_etek_signoff=False,
            )
        )

    if exceeded_max_tier:
        flags.append(
            ReviewFlag(
                code="EAC_EXCEEDS_MAX_LV_TIER",
                severity=ReviewSeverity.BLOCKER,
                category="eac",
                regulation_ref="EAC Standard LV Supply Tiers",
                message=(
                    f"Peak phase demand {max_phase_demand_a:.1f} A exceeds largest tabulated "
                    f"EAC LV tier ({selected_tier.label}); dedicated MV supply design required."
                ),
            )
        )
    elif next_tier is not None and utilization_pct >= 92.0:
        spare_pct = max(0.0, round(100.0 - utilization_pct, 1))
        flags.append(
            ReviewFlag(
                code="EAC_SUPPLY_LOW_HEADROOM",
                severity=ReviewSeverity.WARNING,
                category="eac",
                regulation_ref="EAC Supply Capacity Planning / BS 7671 Reg 311.1",
                message=(
                    f"Diversified load ({total_diversified_kva:.2f} kVA, "
                    f"{max_phase_demand_a:.1f} A/ph) utilizes {utilization_pct:.1f}% of "
                    f"{selected_tier.label} ({spare_pct:.1f}% spare). Strongly consider "
                    f"upgrading to {next_tier.label} for future EV/PV/HVAC expansion."
                ),
                requires_etek_signoff=True,
            )
        )
    elif next_tier is not None and utilization_pct >= 85.0:
        spare_pct = max(0.0, round(100.0 - utilization_pct, 1))
        flags.append(
            ReviewFlag(
                code="EAC_SUPPLY_MODERATE_HEADROOM",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC Supply Capacity Planning / BS 7671 Reg 311.1",
                message=(
                    f"Supply tier {selected_tier.label} is at {utilization_pct:.1f}% utilization "
                    f"({spare_pct:.1f}% spare). Next EAC tier is {next_tier.label}."
                ),
                requires_etek_signoff=False,
            )
        )

    if pv_kva > supply_rules.pv_three_phase_threshold_kva:
        flags.append(
            ReviewFlag(
                code="EAC_PV_THREE_PHASE_MANDATORY",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="EAC 2026 RES Systems for Own Consumption (Annex 1 & 2)",
                message=(
                    f"PV capacity {pv_kva:.2f} kVA > 5.0 kVA mandates a 3-phase EAC supply "
                    "and grid-tie inverter compliance submission (Forms Ε-ΔΔ-806/807/744)."
                ),
            )
        )

    if earthing_system == EarthingSystem.TN_S and not substation_consultation_required:
        flags.append(
            ReviewFlag(
                code="EAC_TNS_PRIVATE_SUBSTATION_ONLY",
                severity=ReviewSeverity.INFO,
                category="eac",
                regulation_ref="Form Η.Μ.Υ. 58.18-1 Section Ι (EAC Public LV Network)",
                message=(
                    "Form Η.Μ.Υ. 58.18-1 Section Ι provides TT and TN-C-S for public EAC LV "
                    "connections; TN-S applies only to private MV/LV transformer substations."
                ),
                requires_etek_signoff=False,
            )
        )

    # BS 7671:2018+A3:2024 Reg 530.3.201 (bidirectional RCBO) & Reg 551.7.2 (busbar backfeed)
    if pv_kva > 0.0:
        pv_i_a = (
            (pv_kva * 1000.0) / (math.sqrt(3.0) * eac_rules.system_nominal.ul_v)
            if supply_phases == 3
            else (pv_kva * 1000.0) / eac_rules.system_nominal.u0_v
        )
        combined_busbar_a = selected_tier.amps + pv_i_a
        busbar_warn = combined_busbar_a > 100.0 and not ct_metering_required
        flags.append(
            ReviewFlag(
                code="BS7671_PV_BIDIRECTIONAL_AND_BUSBAR_CHECK",
                severity=ReviewSeverity.WARNING if busbar_warn else ReviewSeverity.INFO,
                category="bs7671",
                regulation_ref="BS 7671:2018+A3:2024 Reg 530.3.201 & Reg 551.7.2",
                message=(
                    f"PV backfeed ({pv_kva:.1f} kVA = {pv_i_a:.1f} A/phase): specify a "
                    "bidirectional RCBO/RCD on the PV circuit and verify DB busbar rating >= "
                    f"In + Ipv = {combined_busbar_a:.1f} A."
                ),
            )
        )

    if ct_metering_required:
        flags.append(
            ReviewFlag(
                code="EAC_CT_METERING_REQUIRED",
                severity=ReviewSeverity.WARNING,
                category="eac",
                regulation_ref="EAC Metering Specification (>100 A/phase)",
                message=(
                    f"Peak phase demand {max_phase_demand_a:.1f} A exceeds 100 A/phase; "
                    "EAC Current Transformer (CT) metering chamber and panel required."
                ),
            )
        )

    _append_ipf_afdd_and_communal_flags(
        building=building,
        active_profile=active_profile,
        ct_metering_required=ct_metering_required,
        prospective_fault_current_ka=prospective_fault_current_ka,
        substation_warning=substation_warning,
        substation_consultation_required=substation_consultation_required,
        total_diversified_kva=substation_eval_kva,
        flags=flags,
        residential_brief=residential_brief,
        circuits=circuits,
        rcd_socket_max_rating_a=profile_spec.rcd_socket_max_rating_a,
    )

    return EacComplianceResult(
        eac_profile=active_profile,
        supply_phases=supply_phases,
        mandatory_three_phase=mandatory_three_phase,
        three_phase_reasons=three_phase_reasons,
        total_connected_kva=round(total_connected_kva, 2),
        total_diversified_kva=round(total_diversified_kva, 2),
        max_phase_demand_a=round(max_phase_demand_a, 2),
        recommended_supply_tier=selected_tier.label,
        recommended_main_breaker_a=selected_tier.amps,
        supply_tier_utilization_pct=utilization_pct,
        next_supply_tier=next_tier.label if next_tier is not None else None,
        ct_metering_required=ct_metering_required,
        substation_warning=substation_warning,
        substation_consultation_required=substation_consultation_required,
        bathroom_socket_exclusion_m=profile_spec.bathroom_socket_exclusion_m,
        eac_meter_bank=eac_meter_bank,
        flags=flags,
    )
