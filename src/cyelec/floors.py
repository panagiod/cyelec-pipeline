"""Canonical multi-storey floor ordering, bilingual labels & stairwell shaft linking."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from cyelec.models.building import BuildingModel, RoomType
from cyelec.models.electrical import ReportLanguage

_BASEMENT_RE = re.compile(r"^(?:B|UG|SUB|BASEMENT|L-)[-_ ]?(\d*)$")
_UPPER_NUM_F_RE = re.compile(r"^(\d+)(?:F|FL|FLR|ST|ND|RD|TH)?$")
_UPPER_F_NUM_RE = re.compile(r"^(?:F|FL|FLR|L|LEVEL|FLOOR)[-_ ]?(\d+)$")
_SAFE_SLUG_RE = re.compile(r"[^A-Za-z0-9_-]")


def floor_sort_key(floor: str) -> tuple[int, int, str]:
    """Return a vertical bottom-to-top sort key (B3 < B2 < B1 < GF < M < 1F < 2F < RF)."""
    raw = (floor or "GF").strip().upper()
    if raw in ("GF", "G", "0", "0F", "L0", "GROUND", "GROUND FLOOR", "ΙΣΟΓΕΙΟ"):
        return (1, 0, raw)
    if raw in ("M", "MZ", "MEZZ", "MEZZANINE", "ΜΕΣΟΠΑΤΩΜΑ"):
        return (2, 0, raw)
    if raw in ("RF", "ROOF", "PH", "PENTHOUSE", "ATTIC", "ΔΩΜΑ", "ΣΤΕΓΗ"):
        return (4, 0, raw)
    m_b = _BASEMENT_RE.match(raw)
    if m_b:
        lvl = int(m_b.group(1)) if m_b.group(1) else 1
        return (0, -lvl, raw)
    m_nf = _UPPER_NUM_F_RE.match(raw)
    if m_nf:
        lvl = int(m_nf.group(1))
        return (1, 0, raw) if lvl == 0 else (3, lvl, raw)
    m_fn = _UPPER_F_NUM_RE.match(raw)
    if m_fn:
        lvl = int(m_fn.group(1))
        return (1, 0, raw) if lvl == 0 else (3, lvl, raw)
    return (5, 0, raw)


def ordered_building_floors(building: BuildingModel) -> list[str]:
    """Return distinct floors present in a building sorted vertically bottom-to-top."""
    seen: set[str] = set()
    for r in building.rooms:
        if r.floor:
            seen.add(r.floor)
    if not seen:
        for sb in building.sub_boards:
            if sb.floor:
                seen.add(sb.floor)
    return sorted(seen, key=floor_sort_key)


def primary_floor_code(floors: Sequence[str]) -> str:
    """Return the primary (ground) floor code from an ordered sequence of building floors."""
    if not floors:
        return "GF"
    for flr in floors:
        if floor_sort_key(flr)[0] == 1:
            return flr
    for flr in floors:
        if floor_sort_key(flr)[0] > 0:
            return flr
    return floors[0]


def safe_floor_slug(floor: str) -> str:
    """Return a filesystem- and SVG-ID-safe uppercase floor identifier (e.g. GF, 1F, B1)."""
    clean = _SAFE_SLUG_RE.sub("", (floor or "GF").strip().upper())
    return clean or "GF"


def floor_display_name(floor: str, lang: ReportLanguage = ReportLanguage.EN) -> str:
    """Return localized human floor title with floor code (e.g. 'Ground Floor (GF)')."""
    code = (floor or "GF").strip().upper()
    tier, num, _ = floor_sort_key(code)

    if tier == 0:
        n = abs(num)
        en = f"Basement ({code})" if n == 1 else f"Basement {n} ({code})"
        el = f"Υπόγειο ({code})" if n == 1 else f"Υπόγειο {n} ({code})"
    elif tier == 1:
        en = f"Ground Floor ({code})"
        el = f"Ισόγειο ({code})"
    elif tier == 2:
        en = f"Mezzanine ({code})"
        el = f"Μεσοπάτωμα ({code})"
    elif tier == 3:
        ordinals = {1: "First Floor", 2: "Second Floor", 3: "Third Floor", 4: "Fourth Floor"}
        en = f"{ordinals.get(num, f'Floor {num}')} ({code})"
        el = f"{num}ος Όροφος ({code})"
    elif tier == 4:
        en = f"Roof / Penthouse ({code})"
        el = f"Δώμα ({code})"
    else:
        en = f"Level {code}"
        el = f"Επίπεδο {code}"

    if lang == ReportLanguage.EL:
        return el
    if lang == ReportLanguage.BILINGUAL:
        base_en = en.replace(f" ({code})", "")
        base_el = el.replace(f" ({code})", "")
        return f"{base_en} / {base_el} ({code})"
    return en


@dataclass(frozen=True)
class StairwellFloorLink:
    """Cross-floor 2-way / intermediate switching role for a multi-storey stairwell shaft."""

    floor: str
    role: Literal["bottom", "middle", "top"]
    prev_floor: str | None
    next_floor: str | None
    all_floors: tuple[str, ...]


def compute_stairwell_floor_links(building: BuildingModel) -> dict[str, StairwellFloorLink]:
    """Identify linked multi-storey stairwell floors (>= 2 storeys) ordered bottom-to-top.

    Per BS 7671 Reg. 314.1 and Cyprus ETEK practice, stairwells spanning >= 2 floors share a
    single lighting circuit fed from ONE distribution board, switched via 2-way (1G2W) at the
    bottom and top landings and intermediate (1G-INT) switch(es) at all middle landings.
    """
    stair_floors = sorted(
        {r.floor for r in building.rooms if r.normalized_type == RoomType.STAIRWELL},
        key=floor_sort_key,
    )
    if len(stair_floors) < 2:
        return {}
    all_tuple = tuple(stair_floors)
    links: dict[str, StairwellFloorLink] = {}
    last_idx = len(stair_floors) - 1
    for idx, flr in enumerate(stair_floors):
        role: Literal["bottom", "middle", "top"] = (
            "bottom" if idx == 0 else ("top" if idx == last_idx else "middle")
        )
        links[flr] = StairwellFloorLink(
            floor=flr,
            role=role,
            prev_floor=stair_floors[idx - 1] if idx > 0 else None,
            next_floor=stair_floors[idx + 1] if idx < last_idx else None,
            all_floors=all_tuple,
        )
    return links
