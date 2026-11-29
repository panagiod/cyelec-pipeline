"""Backwards-compatible facade for decomposed cyelec.solver.engineering calculators."""

from __future__ import annotations

from cyelec.solver.engineering import (
    compute_din_rail_layouts,
    compute_lightning_risk_iec62305,
    compute_pv_and_storage_engineering,
    compute_room_lumen_checks,
    is_dedicated_rcbo_circuit,
    is_spd_type12_required,
    size_room_luminaires,
)

__all__ = [
    "compute_din_rail_layouts",
    "compute_lightning_risk_iec62305",
    "compute_pv_and_storage_engineering",
    "compute_room_lumen_checks",
    "is_dedicated_rcbo_circuit",
    "is_spd_type12_required",
    "size_room_luminaires",
]
