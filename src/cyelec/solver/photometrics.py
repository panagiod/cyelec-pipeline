"""Point-by-point 2D working-plane photometric illuminance solver (DIALux-Lite).

Replaces single-number average Lumen Method approximations with a vectorized NumPy
point-by-point illuminance grid (`0.25 m x 0.25 m` working plane):
- Exact inverse-square + cosine-cubed direct illuminance from a flux-conserving
  polar intensity distribution I(theta) = ((n + 1) * Phi_m / (2 * pi)) * cos^n(theta).
- Sumpner interior cavity inter-reflection model (ceiling 0.75, walls 0.55, floor 0.20).
- Computes exact E_avg, E_min, E_max, and BS EN 12464-1 uniformity ratio U_0 = E_min / E_avg.
- Emits a compact SVG false-color Lux heatmap `<g class="lux-heatmap">` for E-101 overlays.
"""

from __future__ import annotations

import itertools
import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
from shapely import contains_xy as shapely_contains_xy
from shapely.geometry import Polygon

from cyelec.models.building import BuildingModel, Room, RoomType
from cyelec.models.spatial import DeviceType, PlacedDevice

_LUM_DEVICE_TYPES: frozenset[DeviceType] = frozenset(
    {
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.LINEAR_COVE,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.EXTERIOR_FACADE_LIGHT,
        DeviceType.GARDEN_BOLLARD,
        DeviceType.MIRROR_LIGHT,
    }
)

_FLOOR_LEVEL_ROOMS: frozenset[RoomType] = frozenset(
    {
        RoomType.CORRIDOR,
        RoomType.COMMON_LOBBY,
        RoomType.STAIRWELL,
        RoomType.VERANDA,
        RoomType.PARKING_PILOTIS,
        RoomType.UNDERGROUND_GARAGE,
        RoomType.STORAGE,
        RoomType.LIFT_SHAFT,
    }
)

_LED_EFFICACY_LM_PER_W = 105.0
_MAINTENANCE_FACTOR = 0.80


@dataclass(frozen=True)
class RoomPhotometricGridResult:
    """Computed 2D working-plane illuminance statistics, CIE 117 UGR & grid values for one room."""

    room_id: str
    avg_lux: float
    min_lux: float
    max_lux: float
    uniformity_u0: float
    u0_target: float
    u0_compliant: bool
    grid_points: int
    working_plane_m: float
    xs_mm: tuple[float, ...]
    ys_mm: tuple[float, ...]
    lux_values: tuple[float, ...]
    step_mm: float
    polar_profile_id: str = ""
    ugr_estimated: float = 16.0
    ugr_target: float = 22.0
    ugr_compliant: bool = True


def target_uniformity_u0(room_type: RoomType) -> float:
    """Return BS EN 12464-1 / EN 12464-2 minimum illuminance uniformity U_0 = E_min / E_avg."""
    if room_type in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM):
        return 0.60
    if room_type in (
        RoomType.CORRIDOR,
        RoomType.COMMON_LOBBY,
        RoomType.VERANDA,
        RoomType.STORAGE,
        RoomType.STAIRWELL,
        RoomType.LIFT_SHAFT,
    ):
        return 0.30
    return 0.40


def direct_illuminance_point_lux(
    lumens_maintained: float,
    horizontal_dist_m: float,
    mounting_height_above_wp_m: float,
    beam_exponent_n: float = 1.0,
) -> float:
    """Closed-form direct horizontal illuminance E (lux) from one flux-conserving luminaire.

    Polar distribution: I(theta) = ((n + 1) * Phi_m / (2 * pi)) * cos^n(theta)
    Exact horizontal illuminance: E = I(theta) * cos(theta) / d^2
                                    = I_0 * h^(n+1) / (r^2 + h^2)^((n+3)/2)
    """
    h = max(0.35, mounting_height_above_wp_m)
    i0 = ((beam_exponent_n + 1.0) * lumens_maintained) / (2.0 * math.pi)
    d2 = horizontal_dist_m * horizontal_dist_m + h * h
    return float(i0 * (h ** (beam_exponent_n + 1.0)) / (d2 ** ((beam_exponent_n + 3.0) * 0.5)))


def _beam_exponent(dev: PlacedDevice) -> float:
    """Return polar distribution cosine exponent n (1.0=120° LED downlight, 0.5=wide bulkhead)."""
    if dev.device_type in (
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.MIRROR_LIGHT,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.EXTERIOR_FACADE_LIGHT,
        DeviceType.GARDEN_BOLLARD,
    ):
        return 0.5
    if dev.luminaire_fixture_type and any(
        tok in dev.luminaire_fixture_type.lower() for tok in ("bulkhead", "batten", "vapour")
    ):
        return 0.5
    return 1.0


_FloatArray = np.ndarray[tuple[int, ...], np.dtype[np.float64]]


def _repair_photometric_polygon(room: Room, room_poly: Polygon | None = None) -> Polygon:
    """Return a valid room polygon preserving baseline ``buffer(0.0)`` repair for invalid rings."""
    if room_poly is not None and room_poly.is_valid and not room_poly.is_empty:
        return room_poly
    poly = Polygon([(p.x_mm, p.y_mm) for p in room.polygon_mm])
    if not poly.is_valid:
        fixed = poly.buffer(0.0)
        if hasattr(fixed, "geoms"):
            parts = [g for g in fixed.geoms if isinstance(g, Polygon) and g.area > 0.0]
            poly = max(parts, key=lambda g: g.area) if parts else poly
        elif isinstance(fixed, Polygon) and not fixed.is_empty:
            poly = fixed
    return poly


def _build_eval_grid(
    room: Room,
    poly: Polygon,
    grid_step_mm: float,
) -> tuple[_FloatArray, _FloatArray, float, tuple[float, float, float, float]]:
    """Build masked 2D working-plane coordinates once per room (<= 2500 grid points)."""
    # BS EN 12464-1 standard 0.25m perimeter evaluation inset (fallback to full poly on micro-rooms)
    eval_poly = poly.buffer(-250.0) if room.area_m2 >= 4.0 else poly
    if eval_poly.is_empty or eval_poly.area < 0.25 * poly.area:
        eval_poly = poly

    minx, miny, maxx, maxy = eval_poly.bounds
    step = grid_step_mm
    # Keep large commercial halls & extreme polygons fast and OOM-proof (<=2500 grid points/room)
    if room.area_m2 > 120.0:
        step = max(grid_step_mm, 500.0)
    span_x = max(float(maxx - minx), 1.0)
    span_y = max(float(maxy - miny), 1.0)
    max_grid_cells = 2500.0
    if (span_x / step) * (span_y / step) > max_grid_cells:
        step = max(step, math.sqrt((span_x * span_y) / max_grid_cells))
    step = max(step, span_x / 500.0, span_y / 500.0)

    gx = np.arange(minx + step * 0.5, maxx, step, dtype=np.float64)
    gy = np.arange(miny + step * 0.5, maxy, step, dtype=np.float64)
    if gx.size == 0:
        gx = np.array([(minx + maxx) * 0.5], dtype=np.float64)
    if gy.size == 0:
        gy = np.array([(miny + maxy) * 0.5], dtype=np.float64)

    xx, yy = np.meshgrid(gx, gy)
    mask = shapely_contains_xy(eval_poly, xx, yy)
    px = np.asarray(xx[mask], dtype=np.float64)
    py = np.asarray(yy[mask], dtype=np.float64)

    if px.size == 0:
        rp = poly.representative_point()
        px = np.array([float(rp.x)], dtype=np.float64)
        py = np.array([float(rp.y)], dtype=np.float64)

    return px, py, step, (float(minx), float(miny), float(maxx), float(maxy))


def _sumpner_indirect_params(room: Room, poly: Polygon) -> tuple[float, float, float]:
    """Return ``(rho_bar, f_ref, denom)`` for Sumpner cavity inter-reflection."""
    area_m2 = max(0.5, room.area_m2)
    perim_m = max(2.0, poly.length / 1000.0)
    room_h_m = max(2.2, room.ceiling_height_mm / 1000.0)
    if room.is_outdoor:
        rho_bar = 0.08
        f_ref = 0.30
    else:
        rho_c, rho_w, rho_f = 0.75, 0.55, 0.20
        s_tot = 2.0 * area_m2 + perim_m * room_h_m
        rho_bar = (area_m2 * (rho_c + rho_f) + perim_m * room_h_m * rho_w) / max(s_tot, 1.0)
        f_ref = 0.65
    s_tot = 2.0 * area_m2 + perim_m * room_h_m
    denom = max(s_tot * (1.0 - rho_bar), 0.5)
    return rho_bar, f_ref, denom


def luminaire_source_params(
    room: Room,
    lum: PlacedDevice,
    working_plane_m: float,
    maintenance_factor: float = _MAINTENANCE_FACTOR,
) -> tuple[float, float, float]:
    """Return ``(phi_maintained_lm, height_above_wp_m, beam_exponent_n)`` with falsy fallbacks."""
    lm_raw = float(
        lum.lumens or round(float(lum.luminaire_wattage_w or 15.0) * _LED_EFFICACY_LM_PER_W)
    )
    phi_m = lm_raw * maintenance_factor
    z_m = max(1.8, (lum.mounting_height_mm or room.ceiling_height_mm) / 1000.0)
    h_m = max(0.5, z_m - working_plane_m)
    return phi_m, h_m, _beam_exponent(lum)


class RoomPhotometricGridState:
    """Incremental 2D working-plane illuminance state with separate direct & Sumpner sums."""

    __slots__ = (
        "_custom_prof",
        "_f_ref",
        "_rho_bar",
        "_sumpner_denom",
        "e_direct",
        "eval_bounds_mm",
        "include_indirect",
        "maintenance_factor",
        "px",
        "py",
        "room",
        "step_mm",
        "total_maintained_lm",
        "u0_target",
        "working_plane_m",
    )

    def __init__(
        self,
        *,
        room: Room,
        px: _FloatArray,
        py: _FloatArray,
        step_mm: float,
        eval_bounds_mm: tuple[float, float, float, float],
        working_plane_m: float,
        u0_target: float,
        maintenance_factor: float,
        include_indirect: bool,
        rho_bar: float,
        f_ref: float,
        sumpner_denom: float,
        custom_prof: object | None = None,
    ) -> None:
        self.room = room
        self.px = px
        self.py = py
        self.e_direct: _FloatArray = np.zeros_like(px, dtype=np.float64)
        self.total_maintained_lm = 0.0
        self.step_mm = step_mm
        self.eval_bounds_mm = eval_bounds_mm
        self.working_plane_m = working_plane_m
        self.u0_target = u0_target
        self.maintenance_factor = maintenance_factor
        self.include_indirect = include_indirect
        self._rho_bar = rho_bar
        self._f_ref = f_ref
        self._sumpner_denom = sumpner_denom
        self._custom_prof = custom_prof

    @property
    def grid_points(self) -> int:
        return int(self.px.size)

    def add_point_source(
        self,
        x_mm: float,
        y_mm: float,
        *,
        phi_m: float,
        h_m: float,
        beam_exponent_n: float = 1.0,
    ) -> None:
        """Superpose one luminaire's direct illuminance and maintained flux onto the grid."""
        from cyelec.solver.ies_ldt import PolarPhotometryProfile

        self.total_maintained_lm += phi_m
        if self.px.size == 0:
            return
        # Keep exact `/ 1000.0` (not `* 0.001`) for floating-point parity with baseline
        dx_m = (self.px - x_mm) / 1000.0
        dy_m = (self.py - y_mm) / 1000.0
        r2 = dx_m * dx_m + dy_m * dy_m
        d2 = r2 + h_m * h_m

        if isinstance(self._custom_prof, PolarPhotometryProfile):
            r_horiz = np.sqrt(r2)
            gamma_deg = np.degrees(np.arctan2(r_horiz, h_m))
            i_cd = self._custom_prof.intensity_cd_at_gamma(gamma_deg, phi_m)
            cos_g = h_m / np.sqrt(d2)
            self.e_direct += (i_cd * cos_g) / d2
        else:
            i0 = ((beam_exponent_n + 1.0) * phi_m) / (2.0 * math.pi)
            if beam_exponent_n == 1.0:
                self.e_direct += (i0 * (h_m * h_m)) / (d2 * d2)
            else:
                self.e_direct += (
                    i0
                    * (h_m ** (beam_exponent_n + 1.0))
                    / np.power(d2, (beam_exponent_n + 3.0) * 0.5)
                )

    def add_luminaire(self, lum: PlacedDevice) -> None:
        """Add one :class:`PlacedDevice` luminaire contribution to the cumulative grid."""
        phi_m, h_m, n_exp = luminaire_source_params(
            self.room, lum, self.working_plane_m, self.maintenance_factor
        )
        self.add_point_source(
            lum.location_mm.x_mm,
            lum.location_mm.y_mm,
            phi_m=phi_m,
            h_m=h_m,
            beam_exponent_n=n_exp,
        )

    def indirect_lux(self) -> float:
        """Compute Sumpner cavity inter-reflection component once from total maintained lumens."""
        if self.include_indirect and self.total_maintained_lm > 0.0:
            return (self.total_maintained_lm * self._rho_bar * self._f_ref) / self._sumpner_denom
        return 0.0

    def snapshot_stats(
        self,
    ) -> tuple[_FloatArray, float, float, float, float, bool, float]:
        """Return ``(e_total, avg_lux, min_lux, max_lux, u0, u0_compliant, e_indirect)``."""
        if self.px.size == 0:
            return self.e_direct, 0.0, 0.0, 0.0, 0.0, False, 0.0
        e_indirect = self.indirect_lux()
        e_total = (
            self.e_direct + e_indirect
            if (self.include_indirect and self.total_maintained_lm > 0.0)
            else self.e_direct
        )
        avg_lux = round(float(np.mean(e_total)), 1)
        min_lux = round(float(np.min(e_total)), 1)
        max_lux = round(float(np.max(e_total)), 1)
        # U0 is intentionally computed from already-rounded min_lux and avg_lux (baseline parity).
        u0 = round(min_lux / max(avg_lux, 1e-6), 2)
        u0_ok = u0 >= (self.u0_target - 1e-6)
        return e_total, avg_lux, min_lux, max_lux, u0, u0_ok, e_indirect


def create_incremental_photometric_grid(
    room: Room,
    initial_luminaires: list[PlacedDevice] | None = None,
    *,
    grid_step_mm: float = 250.0,
    maintenance_factor: float = _MAINTENANCE_FACTOR,
    include_indirect: bool = True,
    polar_profile: object | None = None,
    room_poly: Polygon | None = None,
) -> RoomPhotometricGridState:
    """Construct a reusable incremental 2D photometric grid seeded with ``initial_luminaires``."""
    from cyelec.solver.ies_ldt import PolarPhotometryProfile

    custom_prof = polar_profile if isinstance(polar_profile, PolarPhotometryProfile) else None
    poly = _repair_photometric_polygon(room, room_poly)
    wp_m = 0.0 if room.normalized_type in _FLOOR_LEVEL_ROOMS else 0.80
    u0_tgt = target_uniformity_u0(room.normalized_type)

    if poly.is_empty or poly.area <= 1.0:
        empty = np.empty(0, dtype=np.float64)
        return RoomPhotometricGridState(
            room=room,
            px=empty,
            py=empty,
            step_mm=grid_step_mm,
            eval_bounds_mm=(0.0, 0.0, 0.0, 0.0),
            working_plane_m=wp_m,
            u0_target=u0_tgt,
            maintenance_factor=maintenance_factor,
            include_indirect=include_indirect,
            rho_bar=0.0,
            f_ref=0.0,
            sumpner_denom=1.0,
            custom_prof=custom_prof,
        )

    px, py, step, eval_bounds = _build_eval_grid(room, poly, grid_step_mm)
    rho_bar, f_ref, denom = _sumpner_indirect_params(room, poly)
    state = RoomPhotometricGridState(
        room=room,
        px=px,
        py=py,
        step_mm=step,
        eval_bounds_mm=eval_bounds,
        working_plane_m=wp_m,
        u0_target=u0_tgt,
        maintenance_factor=maintenance_factor,
        include_indirect=include_indirect,
        rho_bar=rho_bar,
        f_ref=f_ref,
        sumpner_denom=denom,
        custom_prof=custom_prof,
    )
    if initial_luminaires:
        for lum in initial_luminaires:
            state.add_luminaire(lum)
    return state


def evaluate_room_photometrics_2d(
    room: Room,
    room_luminaires: list[PlacedDevice],
    *,
    grid_step_mm: float = 250.0,
    maintenance_factor: float = _MAINTENANCE_FACTOR,
    include_indirect: bool = True,
    polar_profile: object | None = None,
    compute_ugr: bool = True,
    room_poly: Polygon | None = None,
) -> RoomPhotometricGridResult:
    """Compute 2D working-plane illuminance grid (cos^n or IES/LDT polar curve) & CIE 117 UGR."""
    from cyelec.solver.ies_ldt import (
        PolarPhotometryProfile,
        compute_cie117_ugr,
        select_builtin_polar_profile,
        target_ugr_for_room,
    )

    custom_prof = polar_profile if isinstance(polar_profile, PolarPhotometryProfile) else None
    active_prof = custom_prof or select_builtin_polar_profile(room.normalized_type, room_luminaires)
    ugr_tgt = target_ugr_for_room(room.normalized_type)

    poly = _repair_photometric_polygon(room, room_poly)
    wp_m = 0.0 if room.normalized_type in _FLOOR_LEVEL_ROOMS else 0.80
    u0_tgt = target_uniformity_u0(room.normalized_type)

    if not room_luminaires or poly.is_empty or poly.area <= 1.0:
        return RoomPhotometricGridResult(
            room_id=room.id,
            avg_lux=0.0,
            min_lux=0.0,
            max_lux=0.0,
            uniformity_u0=0.0,
            u0_target=u0_tgt,
            u0_compliant=False,
            grid_points=0,
            working_plane_m=wp_m,
            xs_mm=(),
            ys_mm=(),
            lux_values=(),
            step_mm=grid_step_mm,
            polar_profile_id=active_prof.profile_id,
            ugr_estimated=10.0,
            ugr_target=ugr_tgt,
            ugr_compliant=True,
        )

    state = create_incremental_photometric_grid(
        room,
        room_luminaires,
        grid_step_mm=grid_step_mm,
        maintenance_factor=maintenance_factor,
        include_indirect=include_indirect,
        polar_profile=custom_prof,
        room_poly=poly,
    )
    e_grid, avg_lux, min_lux, max_lux, u0, u0_ok, e_indirect = state.snapshot_stats()

    if compute_ugr:
        ugr_est = compute_cie117_ugr(
            room_bounds_mm=state.eval_bounds_mm,
            ceiling_height_mm=room.ceiling_height_mm,
            luminaires=room_luminaires,
            profile=active_prof,
            indirect_lux=max(e_indirect, avg_lux * 0.25),
            maintenance_factor=maintenance_factor,
        )
        ugr_ok = ugr_est <= (ugr_tgt + 0.5)
    else:
        ugr_est = 16.0
        ugr_ok = True

    return RoomPhotometricGridResult(
        room_id=room.id,
        avg_lux=avg_lux,
        min_lux=min_lux,
        max_lux=max_lux,
        uniformity_u0=u0,
        u0_target=u0_tgt,
        u0_compliant=u0_ok,
        grid_points=state.grid_points,
        working_plane_m=wp_m,
        xs_mm=tuple(state.px.tolist()),
        ys_mm=tuple(state.py.tolist()),
        lux_values=tuple(e_grid.tolist()),
        step_mm=state.step_mm,
        polar_profile_id=active_prof.profile_id,
        ugr_estimated=ugr_est,
        ugr_target=ugr_tgt,
        ugr_compliant=ugr_ok,
    )


def _lux_to_hex_color(lux: float) -> str:
    """Map illuminance (lx) onto a crisp engineering false-color palette (50..550+ lx)."""
    stops: tuple[tuple[float, tuple[int, int, int]], ...] = (
        (30.0, (59, 130, 246)),  # Deep Blue (#3b82f6)
        (110.0, (6, 182, 212)),  # Cyan (#06b6d4)
        (210.0, (34, 197, 94)),  # Emerald (#22c55e)
        (340.0, (234, 179, 8)),  # Amber (#eab308)
        (520.0, (239, 68, 68)),  # Red (#ef4444)
    )
    if lux <= stops[0][0]:
        r, g, b = stops[0][1]
        return f"#{r:02x}{g:02x}{b:02x}"
    if lux >= stops[-1][0]:
        r, g, b = stops[-1][1]
        return f"#{r:02x}{g:02x}{b:02x}"
    for (l0, c0), (l1, c1) in itertools.pairwise(stops):
        if l0 <= lux <= l1:
            t = (lux - l0) / max(l1 - l0, 1e-6)
            r = round(c0[0] + (c1[0] - c0[0]) * t)
            g = round(c0[1] + (c1[1] - c0[1]) * t)
            b = round(c0[2] + (c1[2] - c0[2]) * t)
            return f"#{r:02x}{g:02x}{b:02x}"
    return "#22c55e"


def render_lux_heatmap_svg_group(
    building: BuildingModel,
    devices: list[PlacedDevice],
    *,
    tx: Callable[[float], float],
    ty: Callable[[float], float],
    scale_px_per_mm: float,
    room_ids: set[str] | None = None,
) -> str:
    """Render a compact SVG `<g class="lux-heatmap">` overlay across active rooms."""
    devs_by_room: dict[str, list[PlacedDevice]] = {}
    for d in devices:
        if d.device_type in _LUM_DEVICE_TYPES:
            devs_by_room.setdefault(d.room_id, []).append(d)

    target_rooms = (
        [r for r in building.rooms if r.id in room_ids] if room_ids is not None else building.rooms
    )
    rects: list[str] = [
        '  <g class="lux-heatmap" fill-opacity="0.52" style="pointer-events:none;">'
    ]
    for room in target_rooms:
        lums = devs_by_room.get(room.id, [])
        if not lums:
            continue
        # Adaptive tile step keeps SVG heatmap lightweight (<15 KB residential, fast on 48-room)
        step_mm = 600.0 if (len(target_rooms) > 20 or room.area_m2 > 60.0) else 350.0
        res = evaluate_room_photometrics_2d(room, lums, grid_step_mm=step_mm)
        cell_px = max(2.0, res.step_mm * scale_px_per_mm)
        half = cell_px * 0.5
        rects.extend(_merged_heatmap_rects(res, tx, ty, cell_px, half))
    rects.append("  </g>")
    return "\n".join(rects)


_HEATMAP_LUX_BUCKET = 25.0


def _merged_heatmap_rects(
    res: RoomPhotometricGridResult,
    tx: Callable[[float], float],
    ty: Callable[[float], float],
    cell_px: float,
    half: float,
) -> list[str]:
    """Emit one `<rect>` per horizontal run of equal (10 lx bucketed) colour in each grid row."""
    rows: dict[float, list[tuple[float, str]]] = {}
    for x_mm, y_mm, lv in zip(res.xs_mm, res.ys_mm, res.lux_values, strict=True):
        bucket = round(lv / _HEATMAP_LUX_BUCKET) * _HEATMAP_LUX_BUCKET
        rows.setdefault(round(y_mm, 3), []).append((x_mm, _lux_to_hex_color(bucket)))
    tol = res.step_mm * 1.01
    out: list[str] = []
    for y_mm in sorted(rows):
        cells = sorted(rows[y_mm])
        cy = ty(y_mm)
        run_x0, prev_x, run_col = cells[0][0], cells[0][0], cells[0][1]
        run_n = 1
        for x_mm, col in [*cells[1:], (math.inf, "")]:
            if col == run_col and (x_mm - prev_x) <= tol:
                run_n += 1
                prev_x = x_mm
                continue
            x_px = min(tx(run_x0), tx(prev_x)) - half
            out.append(
                f'    <rect x="{x_px:.1f}" y="{cy - half:.1f}" '
                f'width="{cell_px * run_n + 0.5:.1f}" height="{cell_px + 0.5:.1f}" '
                f'fill="{run_col}" />'
            )
            run_x0, prev_x, run_col, run_n = x_mm, x_mm, col, 1
    return out
