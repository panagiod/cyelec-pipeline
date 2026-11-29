"""CIBSE Lumen Method & 2D point-by-point illuminance checks (BS EN 12464-1)."""

from __future__ import annotations

import math

from cyelec.models.building import BuildingModel, RoomType
from cyelec.models.electrical import (
    ReviewFlag,
    ReviewSeverity,
    RoomLumenCheck,
)
from cyelec.models.spatial import DeviceType, PlacedDevice

_LUM_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.LINEAR_COVE,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.MIRROR_LIGHT,
    }
)

_TARGET_LUX_BY_ROOM: dict[RoomType, int] = {
    RoomType.LIVING_ROOM: 150,
    RoomType.KITCHEN: 300,
    RoomType.KITCHEN_LIVING: 200,
    RoomType.MASTER_BEDROOM: 150,
    RoomType.BEDROOM: 150,
    RoomType.BATHROOM: 200,
    RoomType.ENSUITE: 200,
    RoomType.WC: 150,
    RoomType.CORRIDOR: 100,
    RoomType.UTILITY: 200,
    RoomType.VERANDA: 50,
    RoomType.STORAGE: 100,
    RoomType.OPEN_OFFICE: 500,
    RoomType.MEETING_ROOM: 500,
    RoomType.SERVER_ROOM: 300,
    RoomType.RETAIL_FLOOR: 300,
    RoomType.WAREHOUSE: 200,
    RoomType.PLANT_ROOM: 200,
    RoomType.STAIRWELL: 150,
    RoomType.LIFT_SHAFT: 100,
}

# Standard architectural LED efficacy (lm/W) used for Lumen Method verification
_LED_EFFICACY_LM_PER_W = 105.0
_MAINTENANCE_FACTOR = 0.80


def _utilization_factor_from_room(area_m2: float, ceiling_height_mm: float) -> float:
    """Compute CIBSE Utilization Factor (UF) from Room Index K = (L*W)/(Hm*(L+W))."""
    side_m = math.sqrt(max(area_m2, 1.0))
    hm = max(0.8, (ceiling_height_mm / 1000.0) - 0.80)  # Mounting height above 0.80m working plane
    room_index_k = area_m2 / max(hm * 2.0 * side_m, 0.5)
    # Calibrated residential/commercial ceiling/wall reflectance (75/55/20) LED downlight UF curve
    uf = 0.42 + 0.36 * (1.0 - math.exp(-0.80 * room_index_k))
    return round(min(0.80, max(0.38, uf)), 2)


_BASE_FIXTURE_WATTS: dict[RoomType, float] = {
    RoomType.LIVING_ROOM: 18.0,
    RoomType.KITCHEN: 20.0,
    RoomType.KITCHEN_LIVING: 20.0,
    RoomType.MASTER_BEDROOM: 15.0,
    RoomType.BEDROOM: 15.0,
    RoomType.BATHROOM: 15.0,
    RoomType.ENSUITE: 15.0,
    RoomType.WC: 12.0,
    RoomType.CORRIDOR: 12.0,
    RoomType.UTILITY: 15.0,
    RoomType.VERANDA: 12.0,
    RoomType.STORAGE: 12.0,
    RoomType.OPEN_OFFICE: 40.0,
    RoomType.MEETING_ROOM: 40.0,
    RoomType.SERVER_ROOM: 28.0,
    RoomType.RETAIL_FLOOR: 40.0,
    RoomType.WAREHOUSE: 50.0,
    RoomType.PLANT_ROOM: 24.0,
    RoomType.STAIRWELL: 15.0,
    RoomType.LIFT_SHAFT: 15.0,
}


def size_room_luminaires(
    room_type: RoomType,
    area_m2: float,
    ceiling_height_mm: float,
    min_points: int = 1,
    *,
    is_commercial: bool = False,
) -> tuple[int, float, int, int]:
    """Size luminaire count, watts, lumens & target lux via CIBSE / BS EN 12464-1 & Knowledge DB."""
    from cyelec.knowledge import load_knowledge_db

    kb = load_knowledge_db()
    prov = kb.get_room_provision(room_type)
    kb_min, kb_max, kb_watts = kb.compute_luminaire_count_bounds(
        room_type, area_m2, is_commercial=is_commercial
    )
    target_lux = prov.target_lux
    watts = kb_watts
    # Step up fixture lumen package for very large halls/open-plan spaces (>55 m²)
    if area_m2 >= 55.0 and watts < 24.0:
        watts = 24.0
    uf = _utilization_factor_from_room(area_m2, ceiling_height_mm)
    mf = _MAINTENANCE_FACTOR
    lumens = round(watts * _LED_EFFICACY_LM_PER_W)
    eff_lm_per_fix = max(lumens * uf * mf, 100.0)
    eff_min = max(1, kb_min if not is_commercial else min_points)
    raw_needed = max(eff_min, math.ceil((target_lux * area_m2) / eff_lm_per_fix))
    max_fixtures = kb_max
    if raw_needed > max_fixtures:
        # Scale fixture lumen output cleanly (e.g. multi-lamp pendant / higher-output LED panel)
        req_total_lm = (target_lux * area_m2) / max(uf * mf, 0.35)
        lumens = int(math.ceil(req_total_lm / max_fixtures / 50.0) * 50)
        watts = round(lumens / _LED_EFFICACY_LM_PER_W, 1)
        needed = max_fixtures
    else:
        needed = raw_needed
    return needed, watts, lumens, target_lux


def compute_room_lumen_checks(
    building: BuildingModel,
    devices: list[PlacedDevice],
) -> tuple[list[RoomLumenCheck], list[ReviewFlag]]:
    """Verify room-by-room illuminance via 2D point-by-point BS EN 12464-1 grid physics."""
    from cyelec.solver.photometrics import evaluate_room_photometrics_2d

    checks: list[RoomLumenCheck] = []
    flags: list[ReviewFlag] = []

    devs_by_room: dict[str, list[PlacedDevice]] = {}
    for d in devices:
        if d.device_type in _LUM_DEVICE_TYPES:
            devs_by_room.setdefault(d.room_id, []).append(d)

    for room in building.rooms:
        lums = devs_by_room.get(room.id, [])
        if not lums:
            continue
        n_fix = len(lums)
        total_w = sum(float(d.luminaire_wattage_w or 15.0) for d in lums)
        avg_w = round(total_w / n_fix, 1)
        total_lm = sum(
            int(d.lumens or round(float(d.luminaire_wattage_w or 15.0) * _LED_EFFICACY_LM_PER_W))
            for d in lums
        )
        avg_lm = max(100, round(total_lm / n_fix))
        uf = _utilization_factor_from_room(room.area_m2, room.ceiling_height_mm)
        mf = _MAINTENANCE_FACTOR
        grid_res = evaluate_room_photometrics_2d(room, lums, maintenance_factor=mf)
        achieved_lux = grid_res.avg_lux
        target_lux = _TARGET_LUX_BY_ROOM.get(room.normalized_type, 150)
        # Allow 10% design tolerance on residential average illuminance checks
        compliant = achieved_lux >= (target_lux * 0.90)
        primary_type = lums[0].luminaire_fixture_type or (
            "IP44 Downlight + Mirror" if room.is_wet_room else "Recessed LED Downlight"
        )
        checks.append(
            RoomLumenCheck(
                room_id=room.id,
                room_label=room.raw_label,
                floor=room.floor,
                area_m2=round(room.area_m2, 2),
                fixture_type=primary_type,
                luminaire_count=n_fix,
                watts_per_fixture=avg_w,
                lumens_per_fixture=avg_lm,
                target_lux=target_lux,
                achieved_lux=achieved_lux,
                min_lux=grid_res.min_lux,
                max_lux=grid_res.max_lux,
                uniformity_u0=grid_res.uniformity_u0,
                u0_target=grid_res.u0_target,
                u0_compliant=grid_res.u0_compliant,
                grid_points_evaluated=grid_res.grid_points,
                utilization_factor=uf,
                maintenance_factor=mf,
                compliant=compliant,
            )
        )
        if not compliant:
            flags.append(
                ReviewFlag(
                    code="PHOTOMETRIC_LUX_BELOW_TARGET",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    regulation_ref="BS EN 12464-1 / CIBSE SLL Code for Lighting",
                    message=(
                        f"Room '{room.raw_label}' ({room.area_m2:.1f} m²): 2D grid E_avg="
                        f"{achieved_lux:.0f} lx (E_min={grid_res.min_lux:.0f} lx, "
                        f"U0={grid_res.uniformity_u0:.2f}) vs {target_lux} lx target "
                        f"({n_fix}x {avg_w:g}W LED). Increase lumen output or add task lighting."
                    ),
                    requires_etek_signoff=False,
                )
            )
        elif not grid_res.u0_compliant:
            flags.append(
                ReviewFlag(
                    code="PHOTOMETRIC_UNIFORMITY_LOW",
                    severity=ReviewSeverity.INFO,
                    category="geometry",
                    regulation_ref="BS EN 12464-1 (Illuminance Uniformity U0 = Emin/Eavg)",
                    message=(
                        f"Room '{room.raw_label}' ({room.area_m2:.1f} m²): 2D working-plane "
                        f"U0={grid_res.uniformity_u0:.2f} below {grid_res.u0_target:.2f} "
                        f"target (E_min={grid_res.min_lux:.0f} lx, E_avg={achieved_lux:.0f} lx). "
                        "Consider wider beam optics or splitting into evenly spaced downlights."
                    ),
                    requires_etek_signoff=False,
                )
            )

    return checks, flags
