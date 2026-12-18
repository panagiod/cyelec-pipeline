"""Functional Cyprus L / S / P circuit tagging & load-point counting helpers.

Follows standard Cyprus consulting practice (e.g., L1/L2 lighting, S1/S2/S3 socket finals,
P1/COOKER, P2/AC, P3/H, P4/WH, P5/TR, P7/WD, P8/FR, P14/DW, P15/OVEN, P16/MW, P21/PP)
while keeping internal `spec.circuit_id` (`C1..CN`) immutable for overrides & golden stability.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Literal

from cyelec.models.electrical import CircuitCategory, SolvedCircuit
from cyelec.models.spatial import DeviceType, PlacedDevice

CircuitTagStyle = Literal["cyprus_lsp", "sequential"]

_NON_POINT_LIGHTING_DEVICES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.SWITCH,
        DeviceType.DIMMER_SWITCH,
        DeviceType.STAIRCASE_PUSHBUTTON,
        DeviceType.FAN_ISOLATOR_3P,
        DeviceType.PIR_OCCUPANCY_SENSOR,
    }
)

_NON_POINT_POWER_DEVICES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.EAC_METER_CABINET,
        DeviceType.EARTH_PIT,
        DeviceType.ROOM_THERMOSTAT,
    }
)


def _dedicated_power_suffix(circ: SolvedCircuit) -> str:
    """Return authentic short Cyprus suffix for dedicated `P{n}/<SUFFIX>` circuits."""
    cat = circ.spec.category
    desc_l = circ.spec.description.lower()

    if cat == CircuitCategory.COOKER:
        return "COOKER"
    if "microwave" in desc_l or "m/wave" in desc_l or "μικροκυμ" in desc_l:
        return "MW"
    if cat == CircuitCategory.OVEN or "oven" in desc_l or "φούρν" in desc_l:
        return "OVEN"
    if (
        "waste disposal" in desc_l
        or "skoupidofagos" in desc_l
        or "macerator" in desc_l
        or "σκουπιδοφάγ" in desc_l
    ):
        return "WD"
    if "softener" in desc_l or "αποσκληρ" in desc_l:
        return "SOFT"
    if "fridge" in desc_l or "refrigerator" in desc_l or "ψυγεί" in desc_l:
        return "FR"
    if "dishwasher" in desc_l or "πλυντήριο πιάτ" in desc_l:
        return "DW"
    if "washing" in desc_l or "dryer" in desc_l or "tumble" in desc_l or "πλυντήριο ρούχ" in desc_l:
        return "WM"
    if "towel" in desc_l or "πετσετοκρεμ" in desc_l:
        return "TR"
    if cat == CircuitCategory.WATER_HEATER:
        return "WH"
    if cat == CircuitCategory.WATER_PUMP:
        return "PP"
    if cat == CircuitCategory.SPLIT_AC:
        return "AC"
    if cat == CircuitCategory.HVAC_3P:
        return "VRV" if "vrv" in desc_l or "vrf" in desc_l else "AC"
    if cat == CircuitCategory.HEAT_PUMP:
        return "HP"
    if cat == CircuitCategory.SPACE_HEATING:
        return "BLR" if "boiler" in desc_l or "λέβητ" in desc_l else "H"
    if cat == CircuitCategory.SHUTTERS:
        return "SH"
    if cat == CircuitCategory.EV_CHARGER:
        return "EV"
    if cat == CircuitCategory.POOL:
        return "POOL"
    if cat == CircuitCategory.GATE_GARAGE:
        return "GATE"
    if cat == CircuitCategory.UPS_SERVER:
        return "UPS"
    if cat == CircuitCategory.LIFT:
        return "LIFT"
    if cat == CircuitCategory.FIRE_ALARM:
        return "FA"
    if cat == CircuitCategory.SMOKE_DETECTION:
        return "SD"
    if cat == CircuitCategory.KNX_BUS:
        return "KNX"
    if cat == CircuitCategory.ELV_POWER:
        return "ELV"
    if cat == CircuitCategory.PV:
        return "PV"
    if "jet fan" in desc_l or "co " in desc_l or "vent" in desc_l:
        return "FAN"
    if "hood" in desc_l or "extractor" in desc_l or "απορροφ" in desc_l:
        return "EX"
    if "exterior" in desc_l or "garden" in desc_l or "outdoor" in desc_l:
        return "WP"
    return "PWR"


def count_circuit_load_points(
    devices: list[PlacedDevice],
    circuits: list[SolvedCircuit],
) -> dict[str, int]:
    """Count physical load points per circuit_id (excluding switches/isolators from lights)."""
    cat_by_cid = {c.spec.circuit_id: c.spec.category for c in circuits}
    counts: dict[str, int] = defaultdict(int)
    for dev in devices:
        cid = dev.circuit_id
        if not cid:
            continue
        cat = cat_by_cid.get(cid)
        if cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING):
            if dev.device_type in _NON_POINT_LIGHTING_DEVICES:
                continue
        elif dev.device_type in _NON_POINT_POWER_DEVICES:
            continue
        counts[cid] += 1
    return dict(counts)


def assign_cyprus_circuit_tags(
    circuits: list[SolvedCircuit],
    *,
    point_counts: dict[str, int] | None = None,
    custom_tags: dict[str, str] | None = None,
) -> list[SolvedCircuit]:
    """Assign per-board Cyprus `L{n}` / `S{n}` / `P{n}/SUFFIX` functional tags & point counts."""
    l_idx: dict[str, int] = defaultdict(int)
    s_idx: dict[str, int] = defaultdict(int)
    p_idx: dict[str, int] = defaultdict(int)
    out: list[SolvedCircuit] = []

    for circ in circuits:
        bid = circ.spec.board_id or "DB1"
        cat = circ.spec.category
        if cat == CircuitCategory.LIGHTING:
            l_idx[bid] += 1
            short_t = f"L{l_idx[bid]}"
            full_t = short_t
        elif cat == CircuitCategory.EMERGENCY_LIGHTING:
            l_idx[bid] += 1
            short_t = f"L{l_idx[bid]}"
            full_t = f"{short_t}/EM"
        elif cat in (CircuitCategory.SOCKET_RING, CircuitCategory.SOCKET_RADIAL):
            s_idx[bid] += 1
            short_t = f"S{s_idx[bid]}"
            full_t = short_t
        else:
            p_idx[bid] += 1
            short_t = f"P{p_idx[bid]}"
            suffix = _dedicated_power_suffix(circ)
            full_t = f"{short_t}/{suffix}"

        raw_custom = (
            custom_tags.get(circ.spec.circuit_id, "").strip()
            if custom_tags is not None
            else (circ.custom_tag or "").strip()
        )
        eff_custom = raw_custom[:20] if raw_custom else None
        if eff_custom:
            full_t = eff_custom
            short_t = eff_custom

        pts = (
            point_counts.get(circ.spec.circuit_id, circ.point_count)
            if point_counts is not None
            else circ.point_count
        )
        out.append(
            circ.model_copy(
                update={
                    "custom_tag": eff_custom,
                    "cyprus_tag": full_t,
                    "cyprus_short_tag": short_t,
                    "point_count": max(0, pts),
                }
            )
        )
    return out


def circuit_display_tag(
    circ: SolvedCircuit,
    style: CircuitTagStyle = "cyprus_lsp",
    *,
    short: bool = False,
) -> str:
    """Return display label for a circuit (custom tag if set, else `L1`/`S1`/`P1` or `C1`)."""
    if circ.custom_tag:
        return circ.custom_tag
    if style == "sequential":
        return circ.spec.circuit_id
    if short and circ.cyprus_short_tag:
        return circ.cyprus_short_tag
    if circ.cyprus_tag:
        return circ.cyprus_tag
    return circ.spec.circuit_id


def build_circuit_tag_map(
    circuits: list[SolvedCircuit],
    style: CircuitTagStyle = "cyprus_lsp",
    *,
    short: bool = False,
) -> dict[str, str]:
    """Build `{circuit_id: display_tag}` lookup table for SVG/DXF/HTML renderers."""
    return {c.spec.circuit_id: circuit_display_tag(c, style, short=short) for c in circuits}
