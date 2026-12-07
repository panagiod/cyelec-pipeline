"""IESNA LM-63 (.ies) & EULUMDAT (.ldt) parser, polar library, CIE 117 UGR & EPBD LPD."""

from __future__ import annotations

import bisect
import math
from dataclasses import dataclass
from functools import cached_property
from typing import Literal

import numpy as np

from cyelec.models.building import RoomType
from cyelec.models.spatial import DeviceType, PlacedDevice


@dataclass(frozen=True)
class PolarPhotometryProfile:
    """Normalized luminaire polar candela curve (cd/klm vs vertical gamma angle 0..180 deg)."""

    profile_id: str
    label: str
    format_source: Literal["builtin", "ies_lm63", "eulumdat_ldt"]
    total_lumens: float
    input_watts: float
    luminous_area_m2: float
    v_angles_deg: tuple[float, ...]
    cd_per_klm: tuple[float, ...]

    @cached_property
    def _v_angles_arr(self) -> np.ndarray[tuple[int, ...], np.dtype[np.float64]]:
        arr = np.array(self.v_angles_deg, dtype=np.float64, copy=True)
        arr.setflags(write=False)
        return arr

    @cached_property
    def _cd_per_klm_arr(self) -> np.ndarray[tuple[int, ...], np.dtype[np.float64]]:
        arr = np.array(self.cd_per_klm, dtype=np.float64, copy=True)
        arr.setflags(write=False)
        return arr

    @cached_property
    def _is_sorted_finite(self) -> bool:
        angles = self.v_angles_deg
        cd = self.cd_per_klm
        n = len(angles)
        if n == 0 or n != len(cd):
            return False
        prev = angles[0]
        if not (math.isfinite(prev) and math.isfinite(cd[0])):
            return False
        for i in range(1, n):
            cur = angles[i]
            if not (math.isfinite(cur) and math.isfinite(cd[i])) or cur < prev:
                return False
            prev = cur
        return True

    def __getstate__(self) -> dict[str, object]:
        """Strip cached private arrays so pickles stay compact and unpickle read-only."""
        return {k: v for k, v in self.__dict__.items() if not k.startswith("_")}

    def intensity_cd_at_gamma(
        self,
        gamma_deg: np.ndarray[tuple[int, ...], np.dtype[np.float64]],
        maintained_lumens: float,
    ) -> np.ndarray[tuple[int, ...], np.dtype[np.float64]]:
        """Interpolate luminous intensity I(gamma) in candela for an array of vertical angles."""
        angles = self._v_angles_arr
        cd_klm = self._cd_per_klm_arr
        interp_cd_klm = np.interp(gamma_deg, angles, cd_klm, left=cd_klm[0], right=0.0)
        return np.asarray(interp_cd_klm * (maintained_lumens / 1000.0), dtype=np.float64)

    def intensity_cd_scalar(self, gamma_deg: float, maintained_lumens: float) -> float:
        """Interpolate luminous intensity I(gamma) in candela for a single vertical angle."""
        if not self._is_sorted_finite or math.isnan(gamma_deg):
            arr = np.array([gamma_deg], dtype=np.float64)
            return float(self.intensity_cd_at_gamma(arr, maintained_lumens)[0])
        angles = self.v_angles_deg
        cd = self.cd_per_klm
        if gamma_deg < angles[0]:
            cd_val = cd[0]
        elif gamma_deg > angles[-1]:
            cd_val = 0.0
        elif gamma_deg == angles[-1]:
            cd_val = cd[-1]
        else:
            idx = bisect.bisect_right(angles, gamma_deg) - 1
            x0 = angles[idx]
            y0 = cd[idx]
            if gamma_deg == x0:
                cd_val = y0
            else:
                slope = (cd[idx + 1] - y0) / (angles[idx + 1] - x0)
                if not math.isfinite(slope):
                    arr = np.array([gamma_deg], dtype=np.float64)
                    return float(self.intensity_cd_at_gamma(arr, maintained_lumens)[0])
                cd_val = slope * (gamma_deg - x0) + y0
        return float(cd_val * (maintained_lumens / 1000.0))


# Built-in Cyprus architectural & commercial photometric library (flux-verified cd/klm curves)
BUILTIN_POLAR_PROFILES: dict[str, PolarPhotometryProfile] = {
    "office_panel_ugr19": PolarPhotometryProfile(
        profile_id="office_panel_ugr19",
        label="600x600 Micro-Prismatic LED Panel (UGR<19, 36W 4000lm)",
        format_source="builtin",
        total_lumens=4000.0,
        input_watts=36.0,
        luminous_area_m2=0.336,  # 580mm x 580mm active diffuser
        v_angles_deg=(0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 65.0, 70.0, 75.0, 80.0, 90.0),
        # Sharp high-angle cut-off above 65° per EN 12464-1 DSE screen glare compliance
        cd_per_klm=(435.0, 428.0, 405.0, 362.0, 295.0, 205.0, 105.0, 58.0, 28.0, 14.0, 6.0, 0.0),
    ),
    "led_downlight_120": PolarPhotometryProfile(
        profile_id="led_downlight_120",
        label="Architectural Recessed LED Downlight (105 deg, 15W 1575lm)",
        format_source="builtin",
        total_lumens=1575.0,
        input_watts=15.0,
        luminous_area_m2=0.025,  # Ø180mm recessed trim
        v_angles_deg=(0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0),
        cd_per_klm=(355.0, 348.0, 330.0, 298.0, 250.0, 185.0, 112.0, 48.0, 14.0, 0.0),
    ),
    "ip65_batten": PolarPhotometryProfile(
        profile_id="ip65_batten",
        label="IP65 Vapour-Proof Linear LED Batten (130 deg, 36W 4100lm)",
        format_source="builtin",
        total_lumens=4100.0,
        input_watts=36.0,
        luminous_area_m2=0.144,  # 1200mm x 120mm opal polycarbonate diffuser
        v_angles_deg=(0.0, 10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0),
        cd_per_klm=(285.0, 282.0, 274.0, 260.0, 238.0, 208.0, 168.0, 118.0, 62.0, 18.0),
    ),
    "highbay_90": PolarPhotometryProfile(
        profile_id="highbay_90",
        label="Industrial UFO LED High-Bay (90 deg optic, 100W 13500lm)",
        format_source="builtin",
        total_lumens=13500.0,
        input_watts=100.0,
        luminous_area_m2=0.110,  # Ø375mm lens array
        v_angles_deg=(0.0, 10.0, 20.0, 30.0, 40.0, 45.0, 50.0, 60.0, 70.0, 80.0, 90.0),
        cd_per_klm=(520.0, 512.0, 485.0, 430.0, 330.0, 260.0, 175.0, 75.0, 25.0, 8.0, 0.0),
    ),
    "outdoor_bollard": PolarPhotometryProfile(
        profile_id="outdoor_bollard",
        label="IP65 Exterior Facade Bulkhead / Bollard (Asymmetric Wide)",
        format_source="builtin",
        total_lumens=1200.0,
        input_watts=12.0,
        luminous_area_m2=0.032,
        v_angles_deg=(0.0, 15.0, 30.0, 45.0, 60.0, 75.0, 85.0, 90.0),
        cd_per_klm=(240.0, 250.0, 260.0, 255.0, 210.0, 125.0, 45.0, 10.0),
    ),
}


def select_builtin_polar_profile(
    room_type: RoomType,
    luminaires: list[PlacedDevice],
) -> PolarPhotometryProfile:
    """Select the most representative Cyprus luminaire polar curve for a room."""
    if room_type in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM, RoomType.RETAIL_FLOOR):
        return BUILTIN_POLAR_PROFILES["office_panel_ugr19"]
    if room_type == RoomType.WAREHOUSE:
        return BUILTIN_POLAR_PROFILES["highbay_90"]
    if room_type in (
        RoomType.PARKING_PILOTIS,
        RoomType.UNDERGROUND_GARAGE,
        RoomType.PLANT_ROOM,
        RoomType.METER_ROOM,
        RoomType.STORAGE,
    ):
        return BUILTIN_POLAR_PROFILES["ip65_batten"]
    if room_type == RoomType.VERANDA or any(
        d.device_type
        in (
            DeviceType.OUTDOOR_PIR_LIGHT,
            DeviceType.EXTERIOR_FACADE_LIGHT,
            DeviceType.GARDEN_BOLLARD,
        )
        for d in luminaires
    ):
        return BUILTIN_POLAR_PROFILES["outdoor_bollard"]
    return BUILTIN_POLAR_PROFILES["led_downlight_120"]


def parse_ies_text(text: str, *, profile_id: str = "custom_ies") -> PolarPhotometryProfile:
    """Parse an IESNA LM-63-1995 / LM-63-2002 / LM-63-2019 (.ies) photometric file."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    label = profile_id
    tilt_idx = -1
    for idx, ln in enumerate(lines):
        if ln.upper().startswith("[LUMINAIRE]") or ln.upper().startswith("[LUMCAT]"):
            val = ln.split("]", 1)[1].strip()
            if val:
                label = val
        if ln.upper().startswith("TILT="):
            tilt_idx = idx
            break
    if tilt_idx < 0:
        raise ValueError("Invalid IESNA LM-63 file: missing 'TILT=' header line.")

    # Flatten numeric tokens after TILT=NONE (skip TILT=INCLUDE table if present)
    num_start = tilt_idx + 1
    if not lines[tilt_idx].upper().endswith("NONE"):
        # Skip standard 4-line TILT=INCLUDE block
        num_start += 4
    tokens: list[float] = []
    for ln in lines[num_start:]:
        for tok in ln.replace(",", " ").split():
            tokens.append(float(tok))

    if len(tokens) < 13:
        raise ValueError("Truncated IESNA LM-63 photometric header.")

    n_lamps = max(1, round(tokens[0]))
    lm_per_lamp = float(tokens[1])
    cd_mult = float(tokens[2])
    n_v = round(tokens[3])
    n_h = round(tokens[4])
    units_type = round(tokens[6])  # 1 = feet, 2 = meters
    width = abs(float(tokens[7]))
    length = abs(float(tokens[8]))
    ballast_f = float(tokens[10])
    input_w = max(1.0, float(tokens[12]))

    if n_v < 2 or n_h < 1:
        raise ValueError(f"Invalid IES angle counts: n_v={n_v}, n_h={n_h}.")

    pos = 13
    v_angles = tokens[pos : pos + n_v]
    pos += n_v
    pos += n_h  # Skip horizontal C-plane angles
    cd_needed = n_v * n_h
    if len(tokens) < pos + cd_needed:
        raise ValueError(
            f"Truncated IES candela matrix: expected {cd_needed} values, got {len(tokens) - pos}."
        )

    cd_raw = np.array(tokens[pos : pos + cd_needed], dtype=np.float64).reshape((n_h, n_v))
    cd_avg = np.mean(cd_raw, axis=0) * cd_mult * ballast_f

    # Compute total lumens from lamp header or integrate polar curve if absolute photometry (-1)
    if lm_per_lamp > 0.0:
        total_lm = n_lamps * lm_per_lamp
    else:
        v_rad = np.radians(np.asarray(v_angles, dtype=np.float64))
        total_lm = float(2.0 * math.pi * np.trapezoid(cd_avg * np.sin(v_rad), v_rad))
        total_lm = max(100.0, total_lm)

    cd_per_klm = (cd_avg / (total_lm / 1000.0)).tolist()
    unit_scale = 0.3048 if units_type == 1 else 1.0
    lum_area = max(0.01, (width * unit_scale) * (length * unit_scale))

    return PolarPhotometryProfile(
        profile_id=profile_id,
        label=label,
        format_source="ies_lm63",
        total_lumens=round(total_lm, 1),
        input_watts=round(input_w, 1),
        luminous_area_m2=round(lum_area, 4),
        v_angles_deg=tuple(round(float(a), 2) for a in v_angles),
        cd_per_klm=tuple(round(float(c), 2) for c in cd_per_klm),
    )


def parse_ldt_text(text: str, *, profile_id: str = "custom_ldt") -> PolarPhotometryProfile:
    """Parse an EULUMDAT (.ldt) European photometric file."""
    lines = [ln.strip() for ln in text.splitlines()]
    # Remove trailing blank lines only (EULUMDAT is strictly line-indexed 1..N)
    while lines and not lines[-1]:
        lines.pop()
    if len(lines) < 42:
        raise ValueError("Truncated EULUMDAT (.ldt) file: fewer than 42 lines.")

    label = lines[8].strip() or lines[0].strip() or profile_id
    isym = int(float(lines[2]))
    mc = int(float(lines[3]))  # Number of C-planes
    ng = int(float(lines[5]))  # Number of gamma angles
    if mc < 1 or ng < 2:
        raise ValueError(f"Invalid EULUMDAT Mc={mc}, Ng={ng}.")

    # Luminous area dimensions (lines 15-16 in mm; indices 14, 15)
    lum_len_mm = abs(float(lines[14]))
    lum_wid_mm = abs(float(lines[15]))
    lum_area_m2 = max(0.01, (lum_len_mm / 1000.0) * (lum_wid_mm / 1000.0))

    # Lamp set count (line 26 -> index 25)
    n_lamp_sets = max(1, int(float(lines[25])))
    total_lm = 0.0
    total_w = 0.0
    idx = 26
    for _ in range(n_lamp_sets):
        # 6 lines per lamp set: n_lamps, type, total_flux, color_temp, cri, watts_incl_ballast
        if idx + 5 >= len(lines):
            raise ValueError("Truncated EULUMDAT lamp set header.")
        total_lm += max(0.0, float(lines[idx + 2]))
        total_w += max(0.0, float(lines[idx + 5]))
        idx += 6

    # Skip 10 direct ratios (indices idx..idx+9)
    idx += 10
    # Parse C-plane angles (mc lines) and gamma angles (ng lines)
    if idx + mc + ng > len(lines):
        raise ValueError("Truncated EULUMDAT angle tables.")
    idx += mc
    g_angles = [float(lines[idx + j]) for j in range(ng)]
    idx += ng

    # Number of stored C-planes depends on symmetry code Isym (0..4)
    if isym == 1:
        stored_c = 1
    elif isym in (2, 3):
        stored_c = mc // 2 + 1
    elif isym == 4:
        stored_c = mc // 4 + 1
    else:
        stored_c = mc

    cd_tokens: list[float] = []
    for ln in lines[idx:]:
        for tok in ln.replace(",", " ").split():
            cd_tokens.append(float(tok))
    needed = stored_c * ng
    if len(cd_tokens) < needed:
        raise ValueError(
            f"Truncated EULUMDAT candela table: expected {needed} values, got {len(cd_tokens)}."
        )
    cd_mat = np.array(cd_tokens[:needed], dtype=np.float64).reshape((stored_c, ng))
    cd_per_klm = np.mean(cd_mat, axis=0).tolist()

    return PolarPhotometryProfile(
        profile_id=profile_id,
        label=label,
        format_source="eulumdat_ldt",
        total_lumens=round(max(100.0, total_lm), 1),
        input_watts=round(max(1.0, total_w), 1),
        luminous_area_m2=round(lum_area_m2, 4),
        v_angles_deg=tuple(round(float(a), 2) for a in g_angles),
        cd_per_klm=tuple(round(float(c), 2) for c in cd_per_klm),
    )


def target_ugr_for_room(room_type: RoomType) -> float:
    """BS EN 12464-1 maximum permissible Unified Glare Rating (UGR_L)."""
    if room_type in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM):
        return 19.0
    if room_type in (
        RoomType.RETAIL_FLOOR,
        RoomType.KITCHEN,
        RoomType.SERVER_ROOM,
        RoomType.WAREHOUSE,
        RoomType.PLANT_ROOM,
        RoomType.UTILITY,
        RoomType.METER_ROOM,
    ):
        return 22.0
    return 25.0


def target_lpd_w_per_m2(room_type: RoomType) -> float:
    """Cyprus EPBD / EN 15193-1 / ASHRAE 90.1 target Lighting Power Density (W/m²)."""
    if room_type in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM):
        return 9.0
    if room_type in (RoomType.RETAIL_FLOOR, RoomType.KITCHEN, RoomType.KITCHEN_LIVING):
        return 10.5
    if room_type in (
        RoomType.CORRIDOR,
        RoomType.COMMON_LOBBY,
        RoomType.STAIRWELL,
        RoomType.PARKING_PILOTIS,
        RoomType.UNDERGROUND_GARAGE,
        RoomType.STORAGE,
        RoomType.VERANDA,
    ):
        return 6.0
    return 8.0


def _guth_position_index(h_m: float, r_forward_m: float, t_lateral_m: float) -> float:
    """CIE 117 analytical approximation of the Guth position index p(H/R, T/R)."""
    r_eff = max(0.35, r_forward_m)
    hr = max(0.0, h_m / r_eff)
    tr = abs(t_lateral_m) / r_eff
    d_sq = hr * hr + tr * tr
    # Monotonic fit to CIE 117 Table 4.1 (p=1.0 on line of sight, rising to ~10-16 overhead)
    elev_deg = math.degrees(math.atan2(hr, max(tr, 0.01)))
    expo = (
        (35.2 - 0.31889 * elev_deg - 1.22 * math.exp(-2.0 * hr / 9.0)) * 0.001
        + 0.55 * hr
        + 0.30 * tr
        + 0.12 * d_sq
    )
    p = math.exp(expo)
    return max(1.0, min(16.0, p))


def compute_cie117_ugr(
    *,
    room_bounds_mm: tuple[float, float, float, float],
    ceiling_height_mm: float,
    luminaires: list[PlacedDevice],
    profile: PolarPhotometryProfile,
    indirect_lux: float,
    maintenance_factor: float = 0.80,
) -> float:
    """Compute CIE 117 Unified Glare Rating from a seated observer at mid-wall (eye = 1.2 m)."""
    if not luminaires:
        return 10.0

    minx, miny, maxx, maxy = room_bounds_mm
    span_x = max(1000.0, maxx - minx)
    span_y = max(1000.0, maxy - miny)
    # Place observer at midpoint of shorter end wall looking along the longer room axis
    if span_x >= span_y:
        obs_x_m = minx / 1000.0
        obs_y_m = ((miny + maxy) * 0.5) / 1000.0
        look_x = True
    else:
        obs_x_m = ((minx + maxx) * 0.5) / 1000.0
        obs_y_m = miny / 1000.0
        look_x = False

    eye_h_m = 1.20
    lb = max(8.0, indirect_lux / math.pi)  # Background luminance cd/m² (min 8 cd/m² bright walls)
    a_lum = max(0.015, profile.luminous_area_m2)

    glare_sum = 0.0
    for lum in luminaires:
        lx_m = lum.location_mm.x_mm / 1000.0
        ly_m = lum.location_mm.y_mm / 1000.0
        lz_m = max(2.0, (lum.mounting_height_mm or ceiling_height_mm) / 1000.0)
        h_m = max(0.4, lz_m - eye_h_m)

        if look_x:
            r_fwd = lx_m - obs_x_m
            t_lat = abs(ly_m - obs_y_m)
        else:
            r_fwd = ly_m - obs_y_m
            t_lat = abs(lx_m - obs_x_m)

        if r_fwd <= 0.15:
            continue  # Behind observer field of view

        horiz_m = math.hypot(r_fwd, t_lat)
        dist_m = math.hypot(horiz_m, h_m)
        gamma_deg = math.degrees(math.atan2(horiz_m, h_m))
        cos_g = max(0.12, math.cos(math.radians(gamma_deg)))

        lm_raw = float(lum.lumens or round(float(lum.luminaire_wattage_w or 15.0) * 105.0))
        phi_m = lm_raw * maintenance_factor
        i_cd = profile.intensity_cd_scalar(gamma_deg, phi_m)
        if i_cd <= 0.0:
            continue

        a_proj = a_lum * cos_g
        l_lum = i_cd / max(a_proj, 0.005)
        omega = a_proj / max(dist_m * dist_m, 0.25)
        p_idx = _guth_position_index(h_m, r_fwd, t_lat)
        glare_sum += (l_lum * l_lum * omega) / (p_idx * p_idx)

    if glare_sum <= 1e-6:
        return 12.0
    ugr = 8.0 * math.log10((0.25 / lb) * glare_sum)
    return round(max(10.0, min(30.0, ugr)), 1)
