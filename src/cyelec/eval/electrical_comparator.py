"""Automated quantitative comparator between CyElec outputs and licensed electrical plans."""

from __future__ import annotations

from collections import Counter

from pydantic import BaseModel, ConfigDict, Field

from cyelec.models.building import RoomType
from cyelec.models.spatial import DeviceType, Phase2DesignResult


class GroundTruthElectricalPlan(BaseModel):
    """Reference electrical plan counts extracted from an actual licensed engineer's drawing."""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    project_name: str
    source_standard: str
    is_commercial: bool = False
    expected_floors: int = Field(ge=1)
    expected_rooms: int = Field(ge=1)
    expected_stairwells: int = Field(default=0, ge=0)
    expected_boards: int = Field(default=1, ge=1)
    actual_luminaires: int = Field(ge=0)
    actual_switches: int = Field(ge=0)
    actual_sockets: int = Field(ge=0)
    actual_dedicated_appliances: int = Field(default=0, ge=0)
    actual_emergency_units: int = Field(default=0, ge=0)
    actual_fire_devices: int = Field(default=0, ge=0)
    expected_multi_unit_kitchens: int = Field(default=1, ge=0)
    notes: str = ""


class CategoryComparison(BaseModel):
    """Comparison metrics for a single electrical discipline/category."""

    model_config = ConfigDict(extra="forbid")

    category: str
    cyelec_count: int
    reference_count: int
    ratio: float | None = None
    status: str


class ElectricalComparisonReport(BaseModel):
    """Structured comparison scorecard of CyElec's blind design vs a licensed electrical plan."""

    model_config = ConfigDict(extra="forbid")

    project_id: str
    project_name: str
    source_standard: str
    cyelec_rooms: int
    cyelec_floors: int
    cyelec_stairwells: int
    cyelec_boards: int
    cyelec_circuits: int
    failed_circuits: int
    phase_imbalance_pct: float
    lumen_non_compliant_rooms: int
    multi_unit_kitchens_provisioned: int
    has_emergency_lighting: bool
    has_fire_alarm_devices: bool
    has_shaver_sockets: bool
    categories: list[CategoryComparison]
    engineering_parity_score_pct: float
    findings: list[str]


def _ratio_status(
    cyelec: int,
    ref: int,
    *,
    low: float = 0.55,
    high: float = 1.85,
) -> tuple[float | None, str]:
    if ref <= 0:
        return None, "PRESENT" if cyelec > 0 else "N/A"
    ratio = round(cyelec / float(ref), 2)
    if low <= ratio <= high:
        return ratio, "ALIGNED"
    if ratio < low:
        return ratio, "UNDER"
    return ratio, "OVER"


def compare_against_ground_truth(
    result: Phase2DesignResult,
    gt: GroundTruthElectricalPlan,
) -> ElectricalComparisonReport:
    """Quantitatively compare a blind CyElec Phase2DesignResult against a licensed ground truth."""
    design = result.design
    bldg = design.building
    devs = result.spatial.devices
    counts = Counter(d.device_type for d in devs)

    lum_cnt = (
        counts[DeviceType.LUMINAIRE]
        + counts[DeviceType.PENDANT_LIGHT]
        + counts[DeviceType.WALL_SCONCE]
        + counts[DeviceType.LINEAR_COVE]
        + counts[DeviceType.MIRROR_LIGHT]
        + counts[DeviceType.OUTDOOR_PIR_LIGHT]
    )
    sw_cnt = counts[DeviceType.SWITCH] + counts[DeviceType.DIMMER_SWITCH]
    sock_cnt = counts[DeviceType.SOCKET_TWIN]
    shv_cnt = counts[DeviceType.SHAVER_SOCKET]
    app_cnt = (
        counts[DeviceType.COOKER_OUTLET]
        + counts[DeviceType.OVEN_OUTLET]
        + counts[DeviceType.APPLIANCE_OUTLET]
        + counts[DeviceType.WATER_HEATER_ISOLATOR]
        + counts[DeviceType.KITCHEN_FCU]
    )
    em_cnt = counts[DeviceType.EMERGENCY_LUMINAIRE] + counts[DeviceType.EXIT_SIGN]
    fire_cnt = (
        counts[DeviceType.SMOKE_DETECTOR]
        + counts[DeviceType.HEAT_DETECTOR]
        + counts[DeviceType.FIRE_ALARM_PANEL]
        + counts[DeviceType.FIRE_CALL_POINT]
        + counts[DeviceType.FIRE_SOUNDER]
    )

    floors = len({r.floor for r in bldg.rooms})
    stairs = sum(1 for r in bldg.rooms if r.normalized_type == RoomType.STAIRWELL)
    boards = len(design.din_rail_boards) or (len(bldg.sub_boards) + 1 if bldg.sub_boards else 1)
    failed = sum(1 for c in design.circuits if not c.overall_pass)
    lumen_fail = sum(1 for lc in design.lumen_checks if not lc.compliant)

    # Count distinct kitchen rooms that actually received dedicated appliances or FCUs
    kitchen_ids = {
        r.id for r in bldg.rooms if r.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
    }
    provisioned_kitchens = len(
        {
            d.room_id
            for d in devs
            if d.room_id in kitchen_ids
            and d.device_type
            in (
                DeviceType.COOKER_OUTLET,
                DeviceType.OVEN_OUTLET,
                DeviceType.APPLIANCE_OUTLET,
                DeviceType.KITCHEN_FCU,
            )
        }
    )

    categories: list[CategoryComparison] = []
    for cat_name, cy_v, ref_v, lo, hi in [
        ("Luminaires", lum_cnt, gt.actual_luminaires, 0.50, 2.10),
        ("Switches", sw_cnt, gt.actual_switches, 0.50, 2.20),
        ("Twin Sockets", sock_cnt, gt.actual_sockets, 0.55, 1.85),
        ("Dedicated Appliances", app_cnt, gt.actual_dedicated_appliances, 0.50, 2.50),
        ("Emergency Lighting & Exits", em_cnt, gt.actual_emergency_units, 0.40, 3.00),
        ("Fire Detection & Alarm", fire_cnt, gt.actual_fire_devices, 0.50, 3.00),
    ]:
        ratio, status = _ratio_status(cy_v, ref_v, low=lo, high=hi)
        categories.append(
            CategoryComparison(
                category=cat_name,
                cyelec_count=cy_v,
                reference_count=ref_v,
                ratio=ratio,
                status=status,
            )
        )

    findings: list[str] = []
    score = 0.0
    max_score = 0.0

    # 1. Electrical BS 7671 compliance (25 pts)
    max_score += 25.0
    if failed == 0 and lumen_fail == 0:
        score += 25.0
    else:
        if failed > 0:
            findings.append(f"{failed} BS 7671 circuit(s) failed compliance.")
        if lumen_fail > 0:
            findings.append(f"{lumen_fail} room(s) failed target lux check.")

    # 2. Architectural structure: floors, stairwells & board hierarchy (20 pts)
    max_score += 20.0
    if floors >= gt.expected_floors:
        score += 8.0
    else:
        findings.append(f"Detected {floors}/{gt.expected_floors} storey(s).")
    if stairs >= gt.expected_stairwells:
        score += 6.0
    else:
        findings.append(f"Detected {stairs}/{gt.expected_stairwells} stairwell(s).")
    if boards >= gt.expected_boards:
        score += 6.0
    else:
        findings.append(f"Generated {boards}/{gt.expected_boards} distribution board(s).")

    # 3. Quantitative device-count parity across lighting, switches, sockets (30 pts)
    for cat in categories[:3]:
        if cat.reference_count <= 0:
            continue
        max_score += 10.0
        if cat.status == "ALIGNED":
            score += 10.0
        elif cat.ratio is not None:
            # Partial credit scaled smoothly by log-distance from ideal band
            score += max(2.0, 10.0 - abs(1.0 - cat.ratio) * 3.0)
            findings.append(
                f"{cat.category}: CyElec={cat.cyelec_count} vs Ref={cat.reference_count} "
                f"(ratio={cat.ratio:.2f}, {cat.status})."
            )

    # 4. Life safety & multi-unit completeness (25 pts)
    max_score += 25.0
    if gt.actual_emergency_units > 0 or gt.is_commercial or gt.expected_stairwells > 0:
        if em_cnt > 0:
            score += 10.0
        else:
            findings.append("Missing BS 5266-1 emergency lighting / exit signs.")
    else:
        score += 10.0

    if fire_cnt > 0:
        score += 8.0
    else:
        findings.append("Missing BS 5839 fire detection devices.")

    if (
        gt.expected_multi_unit_kitchens <= 0
        or provisioned_kitchens >= gt.expected_multi_unit_kitchens
    ):
        score += 7.0
    else:
        findings.append(
            f"Multi-unit kitchen appliances: {provisioned_kitchens}/"
            f"{gt.expected_multi_unit_kitchens} kitchen(s) provisioned."
        )

    parity_pct = round((score / max(max_score, 1.0)) * 100.0, 1)
    imbalance_pct = (
        round(design.phase_balance.imbalance_pct, 2) if design.phase_balance is not None else 0.0
    )
    return ElectricalComparisonReport(
        project_id=gt.project_id,
        project_name=gt.project_name,
        source_standard=gt.source_standard,
        cyelec_rooms=len(bldg.rooms),
        cyelec_floors=floors,
        cyelec_stairwells=stairs,
        cyelec_boards=boards,
        cyelec_circuits=len(design.circuits),
        failed_circuits=failed,
        phase_imbalance_pct=imbalance_pct,
        lumen_non_compliant_rooms=lumen_fail,
        multi_unit_kitchens_provisioned=provisioned_kitchens,
        has_emergency_lighting=(em_cnt > 0),
        has_fire_alarm_devices=(fire_cnt > 0),
        has_shaver_sockets=(shv_cnt > 0),
        categories=categories,
        engineering_parity_score_pct=parity_pct,
        findings=findings,
    )
