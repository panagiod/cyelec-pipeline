"""Format-agnostic architectural sign & symbol recognition (CAD blocks, BIM families & vectors).

Recognizes universal architectural plan signs without ML weights or network calls:
1. Named CAD INSERT blocks & IFC BIM families across EN/EL/DE/FR/IT/ES/NL/TR/ZH.
2. Pure geometric vector symbols drawn from raw LINE / ARC / CIRCLE primitives:
   - Staircases (parallel equidistant tread runs)
   - Lift / elevator shafts (corner-to-corner diagonal X cross)
   - Kitchen hobs (3-5 burner circle clusters) & worktop counters
   - Beds with pillow rectangles
   - Bathtubs, shower trays (square + X / drain), and WC cistern + bowl pairs
   - Office desk grids & conference/dining tables with chair arrays
"""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from shapely import GEOSException
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import polygonize, snap, unary_union
from shapely.prepared import prep

from cyelec.models.building import Point2D, RoomType
from cyelec.standards_loader import normalize_label

FixtureHint = Literal["bathtub", "shower_tray", "basin", "wc", "sink"]
FurnitureHint = Literal[
    "bed",
    "tv",
    "sofa",
    "wardrobe",
    "dining_table",
    "kitchen_counter",
    "stove",
    "fridge",
]


@dataclass(frozen=True)
class ArchitecturalSign:
    """One recognized architectural symbol/sign anchored in millimetre plan coordinates."""

    sign_type: str
    room_vote: RoomType
    weight: float
    centroid_mm: Point2D
    evidence: str
    fixture_hint: FixtureHint | None = None
    furniture_hint: FurnitureHint | None = None


@dataclass(frozen=True)
class _Rect2D:
    """Axis-aligned rectangle recovered from raw CAD/PDF vector line segments."""

    minx: float
    miny: float
    maxx: float
    maxy: float

    @property
    def width(self) -> float:
        return self.maxx - self.minx

    @property
    def height(self) -> float:
        return self.maxy - self.miny

    @property
    def short(self) -> float:
        return min(self.width, self.height)

    @property
    def long(self) -> float:
        return max(self.width, self.height)

    @property
    def cx(self) -> float:
        return (self.minx + self.maxx) * 0.5

    @property
    def cy(self) -> float:
        return (self.miny + self.maxy) * 0.5

    def contains_center(self, other: _Rect2D, margin: float = 40.0) -> bool:
        return (self.minx - margin) <= other.cx <= (self.maxx + margin) and (
            self.miny - margin
        ) <= other.cy <= (self.maxy + margin)


# Ordered specific -> general rules for CAD block names & IFC family/object types
_BLOCK_SIGN_RULES: tuple[
    tuple[
        tuple[str, ...],
        str,
        RoomType,
        float,
        FixtureHint | None,
        FurnitureHint | None,
    ],
    ...,
] = (
    # Vertical circulation signs
    (
        ("elev dr", "elevator", "elevater", "aufzug", "ascenseur", "lift", "evtr"),
        "block_lift",
        RoomType.LIFT_SHAFT,
        4.6,
        None,
        None,
    ),
    (
        ("stair", "treppe", "trappen", "trapbordes", "escalier", "escalera", "railing", "handrail"),
        "block_stair",
        RoomType.STAIRWELL,
        4.2,
        None,
        None,
    ),
    # Sanitary signs (wet rooms - BS 7671 Section 701 life safety)
    (
        ("bathtub", "bath tub", "badewanne", "wanne", "baignoire", "banera", "μπανιερ"),
        "block_bathtub",
        RoomType.BATHROOM,
        4.4,
        "bathtub",
        None,
    ),
    (
        ("shower", "dusche", "douche", "ducha", "ada shower", "ντουσ", "ντουζ"),
        "block_shower",
        RoomType.BATHROOM,
        4.2,
        "shower_tray",
        None,
    ),
    (
        (
            "toilet",
            "commode",
            "urinal",
            "bidet",
            "inodoro",
            "grab bar",
            "toilet partition",
            "wc",
            "lvtry",
            "λεκαν",
        ),
        "block_wc",
        RoomType.WC,
        3.8,
        "wc",
        None,
    ),
    (
        (
            "washbasin",
            "cornerbasin",
            "basin",
            "lavatory",
            "waschbecken",
            "lavabo",
            "vanity",
            "faucet - bathroom",
            "νιπτηρ",
        ),
        "block_basin",
        RoomType.BATHROOM,
        2.6,
        "basin",
        None,
    ),
    # Kitchen signs
    (
        (
            "cooktop",
            "cktop",
            "cooker",
            "stove",
            "estufa",
            "hob",
            "burner",
            "gas",
            "range",
            "oven",
            "κουζινα_εστ",
        ),
        "block_stove",
        RoomType.KITCHEN,
        4.2,
        None,
        "stove",
    ),
    (
        ("fridge", "refrig", "sngref", "dblref", "freezer", "nevera", "nev", "dishwasher", "ψυγει"),
        "block_fridge",
        RoomType.KITCHEN,
        3.4,
        None,
        "fridge",
    ),
    (
        (
            "kitchen sink",
            "double sink",
            "counter top w sink",
            "sink",
            "fregadero",
            "freg",
            "νεροχυτ",
        ),
        "block_sink",
        RoomType.KITCHEN,
        2.0,
        "sink",
        None,
    ),
    (
        ("counter top", "base cabinet", "kitchen_counter", "worktop", "island", "isla", "παγκ"),
        "block_counter",
        RoomType.KITCHEN,
        1.8,
        None,
        "kitchen_counter",
    ),
    # Bedroom signs
    (
        (
            "doublebed",
            "singlebed",
            "bed -",
            "queen",
            "king",
            "twin bed",
            "bunk",
            "bett",
            "yatak",
            "cama",
            "κρεβατ",
            "bed",
        ),
        "block_bed",
        RoomType.BEDROOM,
        4.2,
        None,
        "bed",
    ),
    # Commercial office / reception / clinical signs
    (
        ("empfang", "reception", "front desk"),
        "block_reception",
        RoomType.OPEN_OFFICE,
        3.8,
        None,
        None,
    ),
    (
        ("conference", "boardroom", "meeting table"),
        "block_conference",
        RoomType.MEETING_ROOM,
        3.8,
        None,
        "dining_table",
    ),
    (
        (
            "schreibtisch",
            "drehstuhl",
            "workstation",
            "desk -",
            "chair - desk",
            "office chair",
            "file cabinet",
            "filing",
            "dental chair",
            "exam table",
            "desk",
        ),
        "block_office_desk",
        RoomType.OPEN_OFFICE,
        3.2,
        None,
        None,
    ),
    # Workshop / garage / loading bay signs (before sofa so Overhead-Sectional never hits sofa)
    (
        ("overhead-sectional", "overhead sectional", "workbench", "lathe", "welder", "pallet rack"),
        "block_workshop",
        RoomType.WAREHOUSE,
        3.8,
        None,
        None,
    ),
    # Living / dining / TV signs
    (
        (
            "entertainment center",
            "television",
            "t v",
            "tv",
            "τηλεορ",
        ),
        "block_tv",
        RoomType.LIVING_ROOM,
        2.4,
        None,
        "tv",
    ),
    (
        (
            "sofa",
            "couch",
            "loveseat",
            "sectional sofa",
            "armchair",
            "sillon",
            "καναπ",
        ),
        "block_sofa_tv",
        RoomType.LIVING_ROOM,
        3.2,
        None,
        "sofa",
    ),
    (
        ("dining set", "dining", "comedor", "τραπεζ"),
        "block_dining",
        RoomType.LIVING_ROOM,
        2.8,
        None,
        "dining_table",
    ),
    (
        ("washer", "washing machine", "dryer", "laundry", "lavadora", "lavad"),
        "block_laundry",
        RoomType.UTILITY,
        3.6,
        None,
        None,
    ),
    (
        ("boiler", "chiller", "ahu", "generator", "transformer", "switchgear"),
        "block_mep_plant",
        RoomType.PLANT_ROOM,
        3.8,
        None,
        None,
    ),
    (
        ("server", "rack", "ups"),
        "block_server_rack",
        RoomType.SERVER_ROOM,
        3.8,
        None,
        None,
    ),
    (
        ("wardrobe", "closet", "ντουλαπ"),
        "block_wardrobe",
        RoomType.BEDROOM,
        1.2,
        None,
        "wardrobe",
    ),
)


def classify_arch_block_or_element(
    name: str,
    centroid_mm: Point2D,
    *,
    layer: str = "",
) -> ArchitecturalSign | None:
    """Classify a CAD INSERT block name or IFC element family into an ArchitecturalSign."""
    raw = f"{name} {layer}".strip()
    if not raw:
        return None
    norm = normalize_label(raw.replace("_", " ").replace(".", ""))
    if not norm:
        return None
    tokens = set(norm.split())

    for keywords, sign_type, room_vote, weight, fixt_hint, furn_hint in _BLOCK_SIGN_RULES:
        for kw in keywords:
            if len(kw) <= 3:
                if kw in tokens:
                    return ArchitecturalSign(
                        sign_type=sign_type,
                        room_vote=room_vote,
                        weight=weight,
                        centroid_mm=centroid_mm,
                        evidence=f"block/element '{name}'",
                        fixture_hint=fixt_hint,
                        furniture_hint=furn_hint,
                    )
            elif kw in norm:
                return ArchitecturalSign(
                    sign_type=sign_type,
                    room_vote=room_vote,
                    weight=weight,
                    centroid_mm=centroid_mm,
                    evidence=f"block/element '{name}'",
                    fixture_hint=fixt_hint,
                    furniture_hint=furn_hint,
                )
    return None


def _detect_stair_treads(
    segs: list[tuple[float, float, float, float]],
    room_poly: Polygon,
) -> ArchitecturalSign | None:
    """Detect >=5 parallel equidistant tread lines (170-380 mm pitch, >=550 mm wide)."""
    if len(segs) < 5:
        return None
    # Group candidate tread lines by orientation bucket (5 deg)
    buckets: dict[int, list[tuple[float, float, float, float, float]]] = {}
    for x0, y0, x1, y1 in segs:
        dx, dy = x1 - x0, y1 - y0
        length = math.hypot(dx, dy)
        if not (550.0 <= length <= 2900.0):
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        b = round(ang / 5.0) % 36
        rad = math.radians(b * 5.0)
        ux, uy = math.cos(rad), math.sin(rad)
        nx, ny = -uy, ux
        p_along0 = x0 * ux + y0 * uy
        p_along1 = x1 * ux + y1 * uy
        lo_a, hi_a = (p_along0, p_along1) if p_along0 <= p_along1 else (p_along1, p_along0)
        perp = 0.5 * ((x0 + x1) * nx + (y0 + y1) * ny)
        buckets.setdefault(b, []).append((perp, lo_a, hi_a, length, (x0 + x1) * 0.5))

    for group in buckets.values():
        if len(group) < 5:
            continue
        group.sort(key=lambda item: item[0])
        # Deduplicate near-identical double lines (< 60 mm apart)
        dedup: list[tuple[float, float, float, float, float]] = [group[0]]
        for item in group[1:]:
            if item[0] - dedup[-1][0] >= 60.0:
                dedup.append(item)
        if len(dedup) < 5:
            continue

        # Sliding window for >=5 aligned equidistant treads
        run: list[tuple[float, float, float, float, float]] = [dedup[0]]
        gaps: list[float] = []
        for item in dedup[1:]:
            prev = run[-1]
            gap = item[0] - prev[0]
            ov = min(item[2], prev[2]) - max(item[1], prev[1])
            min_len = min(item[3], prev[3])
            if 170.0 <= gap <= 385.0 and ov >= 0.55 * min_len:
                run.append(item)
                gaps.append(gap)
                if len(run) >= 5:
                    mean_g = sum(gaps) / len(gaps)
                    var_g = sum((g - mean_g) ** 2 for g in gaps) / len(gaps)
                    if mean_g > 0.0 and (math.sqrt(var_g) / mean_g) <= 0.30:
                        c = room_poly.centroid
                        return ArchitecturalSign(
                            sign_type="stair_treads",
                            room_vote=RoomType.STAIRWELL,
                            weight=4.5,
                            centroid_mm=Point2D(x_mm=round(c.x, 1), y_mm=round(c.y, 1)),
                            evidence=f"{len(run)} parallel treads @ {mean_g:.0f} mm pitch",
                        )
            else:
                run = [item]
                gaps = []
    return None


def _detect_lift_shaft_x(
    segs: list[tuple[float, float, float, float]],
    room_poly: Polygon,
) -> ArchitecturalSign | None:
    """Detect universal elevator-shaft diagonal X cross inside a compact shaft enclosure."""
    area_m2 = room_poly.area / 1_000_000.0
    if not (1.4 <= area_m2 <= 9.5):
        return None
    minx, miny, maxx, maxy = room_poly.bounds
    bw, bh = maxx - minx, maxy - miny
    if min(bw, bh) < 950.0 or (max(bw, bh) / max(min(bw, bh), 1.0)) > 1.85:
        return None
    diag_len = math.hypot(bw, bh)
    cx, cy = (minx + maxx) * 0.5, (miny + maxy) * 0.5

    diags: list[tuple[float, float, float, float, float]] = []
    for x0, y0, x1, y1 in segs:
        dx, dy = x1 - x0, y1 - y0
        seg_len = math.hypot(dx, dy)
        if seg_len < 0.55 * diag_len:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        # Must be genuinely diagonal (not axis-aligned wall edge)
        if ang < 18.0 or ang > 162.0 or (72.0 <= ang <= 108.0):
            continue
        mx, my = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        if math.hypot(mx - cx, my - cy) <= 0.28 * diag_len:
            diags.append((x0, y0, x1, y1, ang))

    for i in range(len(diags)):
        for j in range(i + 1, len(diags)):
            diff = abs(diags[i][4] - diags[j][4])
            ang_between = min(diff, 180.0 - diff)
            if 38.0 <= ang_between <= 142.0:
                return ArchitecturalSign(
                    sign_type="lift_shaft_x",
                    room_vote=RoomType.LIFT_SHAFT,
                    weight=4.6,
                    centroid_mm=Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1)),
                    evidence="diagonal shaft X symbol",
                )
    return None


def _detect_kitchen_hob(
    circles: list[tuple[float, float, float]],
) -> ArchitecturalSign | None:
    """Detect 3-5 burner circles (r=40-150 mm) clustered inside a 420-980 mm cooktop box."""
    burners = [(x, y, r) for x, y, r in circles if 40.0 <= r <= 150.0]
    if len(burners) < 3:
        return None
    used: set[int] = set()
    for i, (x0, y0, _r0) in enumerate(burners):
        if i in used:
            continue
        cluster = [
            j
            for j, (xj, yj, _rj) in enumerate(burners)
            if abs(xj - x0) <= 680.0 and abs(yj - y0) <= 680.0
        ]
        if 3 <= len(cluster) <= 6:
            xs = [burners[j][0] for j in cluster]
            ys = [burners[j][1] for j in cluster]
            span_x = max(xs) - min(xs)
            span_y = max(ys) - min(ys)
            if 150.0 <= max(span_x, span_y) <= 820.0 and min(span_x, span_y) >= 120.0:
                used.update(cluster)
                cx = sum(xs) / len(xs)
                cy = sum(ys) / len(ys)
                return ArchitecturalSign(
                    sign_type="kitchen_hob",
                    room_vote=RoomType.KITCHEN,
                    weight=4.3,
                    centroid_mm=Point2D(x_mm=round(cx, 1), y_mm=round(cy, 1)),
                    evidence=f"{len(cluster)}-burner hob circle cluster",
                    furniture_hint="stove",
                )
    return None


def _midpoint_safe(a: float, b: float) -> float:
    """Compute overflow-free midpoint bit-identical to `(a + b) * 0.5` when finite."""
    s = a + b
    return s * 0.5 if math.isfinite(s) else a * 0.5 + b * 0.5


def _has_vertical_side_sorted(
    vert_sorted: list[tuple[float, float, float]],
    vert_xs: list[float],
    target: float,
    lo_y: float,
    hi_y: float,
    tol_mm: float,
) -> bool:
    """Return True if any vertical segment aligns with `target` and spans `[lo_y, hi_y]`."""
    pad = tol_mm + math.ulp(max(abs(target), tol_mm, 1.0)) * 4.0
    lo_idx = bisect_left(vert_xs, target - pad)
    hi_idx = bisect_right(vert_xs, target + pad)
    for k in range(lo_idx, hi_idx):
        vx, vy0, vy1 = vert_sorted[k]
        if abs(vx - target) <= tol_mm and vy0 <= lo_y + tol_mm and vy1 >= hi_y - tol_mm:
            return True
    return False


def _extract_axis_rectangles_direct(
    horz: list[tuple[float, float, float]],
    vert: list[tuple[float, float, float]],
    tol_mm: float,
) -> list[_Rect2D]:
    """Direct exact scan used for `tol_mm == +inf` (bounded at H, V <= 250)."""
    rects: list[_Rect2D] = []
    seen: set[tuple[int, int, int, int]] = set()
    for i in range(len(horz)):
        y1, xa0, xa1 = horz[i]
        for j in range(i + 1, len(horz)):
            y2, xb0, xb1 = horz[j]
            if not (120.0 <= abs(y2 - y1) <= 3500.0):
                continue
            if abs(xa0 - xb0) > tol_mm or abs(xa1 - xb1) > tol_mm:
                continue
            lo_y, hi_y = (y1, y2) if y1 < y2 else (y2, y1)
            lo_x = _midpoint_safe(xa0, xb0)
            hi_x = _midpoint_safe(xa1, xb1)
            if not (120.0 <= (hi_x - lo_x) <= 4500.0):
                continue
            if not (
                math.isfinite(lo_x)
                and math.isfinite(hi_x)
                and math.isfinite(lo_y)
                and math.isfinite(hi_y)
            ):
                continue
            has_left = any(
                abs(vx - lo_x) <= tol_mm and vy0 <= lo_y + tol_mm and vy1 >= hi_y - tol_mm
                for vx, vy0, vy1 in vert
            )
            if not has_left:
                continue
            has_right = any(
                abs(vx - hi_x) <= tol_mm and vy0 <= lo_y + tol_mm and vy1 >= hi_y - tol_mm
                for vx, vy0, vy1 in vert
            )
            if not has_right:
                continue
            key = (round(lo_x / 60), round(lo_y / 60), round(hi_x / 60), round(hi_y / 60))
            if key not in seen:
                seen.add(key)
                rects.append(_Rect2D(lo_x, lo_y, hi_x, hi_y))
                if len(rects) >= 60:
                    return rects
    return rects


_NEIGHBOR_OFFSETS_3X3: tuple[tuple[int, int], ...] = (
    (-1, -1),
    (-1, 0),
    (-1, 1),
    (0, -1),
    (0, 0),
    (0, 1),
    (1, -1),
    (1, 0),
    (1, 1),
)


def _extract_axis_rectangles(
    segs: list[tuple[float, float, float, float]],
    *,
    tol_mm: float = 45.0,
) -> list[_Rect2D]:
    """Recover orthogonal axis-aligned fixture/furniture rectangles from raw line segments."""
    if math.isnan(tol_mm) or tol_mm < 0.0:
        return []
    from cyelec.rust_accel import get_geom

    rust_geom = get_geom()
    if rust_geom is not None:
        return [
            _Rect2D(lo_x, lo_y, hi_x, hi_y)
            for lo_x, lo_y, hi_x, hi_y in rust_geom.extract_axis_rectangles(segs, tol_mm)
        ]

    horz: list[tuple[float, float, float]] = []  # (y, x0, x1)
    vert: list[tuple[float, float, float]] = []  # (x, y0, y1)
    for x0, y0, x1, y1 in segs:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        if dx >= 120.0 and dy <= 15.0:
            horz.append((_midpoint_safe(y0, y1), min(x0, x1), max(x0, x1)))
        elif dy >= 120.0 and dx <= 15.0:
            vert.append((_midpoint_safe(x0, x1), min(y0, y1), max(y0, y1)))

    if len(horz) < 2 or len(vert) < 2 or len(horz) > 250 or len(vert) > 250:
        return []

    if math.isinf(tol_mm):
        return _extract_axis_rectangles_direct(horz, vert, tol_mm)

    vert_finite = [v for v in vert if math.isfinite(v[0])]
    if not vert_finite:
        return []
    vert_sorted = sorted(vert_finite, key=lambda v: v[0])
    vert_xs = [v[0] for v in vert_sorted]

    finite_h_indices = [
        i
        for i, (y, x0, x1) in enumerate(horz)
        if math.isfinite(y) and math.isfinite(x0) and math.isfinite(x1)
    ]
    if len(finite_h_indices) < 2:
        return []

    min_x = min(horz[i][1] for i in finite_h_indices)
    max_x = max(horz[i][2] for i in finite_h_indices)
    span_x = max_x - min_x
    # 1.05x cell strictly exceeds tol_mm so |a - b| <= tol_mm => |bin(a) - bin(b)| <= 1 up to 1e12
    cell = max(tol_mm, 1.0) * 1.05
    use_grid = math.isfinite(span_x) and (span_x / cell) <= 1e12

    buckets: dict[tuple[int, int], list[int]] = defaultdict(list)
    h_bins: dict[int, tuple[int, int]] = {}
    horz_by_x0_idx: list[int] = []
    horz_by_x0_vals: list[float] = []
    if use_grid:
        for i in finite_h_indices:
            _y, x0, x1 = horz[i]
            bk = (math.floor((x0 - min_x) / cell), math.floor((x1 - min_x) / cell))
            h_bins[i] = bk
            buckets[bk].append(i)
    else:
        horz_by_x0_idx = sorted(finite_h_indices, key=lambda i: horz[i][1])
        horz_by_x0_vals = [horz[i][1] for i in horz_by_x0_idx]

    rects: list[_Rect2D] = []
    seen: set[tuple[int, int, int, int]] = set()
    for i in finite_h_indices:
        y1, xa0, xa1 = horz[i]
        cand_js: list[int] = []
        if use_grid:
            bx0, bx1 = h_bins[i]
            for ox, oy in _NEIGHBOR_OFFSETS_3X3:
                members = buckets.get((bx0 + ox, bx1 + oy))
                if not members:
                    continue
                for j in members:
                    if j <= i:
                        continue
                    y2, xb0, xb1 = horz[j]
                    if (
                        120.0 <= abs(y2 - y1) <= 3500.0
                        and abs(xa0 - xb0) <= tol_mm
                        and abs(xa1 - xb1) <= tol_mm
                    ):
                        cand_js.append(j)
        else:
            pad_x = tol_mm + math.ulp(max(abs(xa0), tol_mm, 1.0)) * 4.0
            lo_h = bisect_left(horz_by_x0_vals, xa0 - pad_x)
            hi_h = bisect_right(horz_by_x0_vals, xa0 + pad_x)
            for k in range(lo_h, hi_h):
                j = horz_by_x0_idx[k]
                if j <= i:
                    continue
                y2, xb0, xb1 = horz[j]
                if (
                    120.0 <= abs(y2 - y1) <= 3500.0
                    and abs(xa0 - xb0) <= tol_mm
                    and abs(xa1 - xb1) <= tol_mm
                ):
                    cand_js.append(j)

        if not cand_js:
            continue
        cand_js.sort()
        for j in cand_js:
            y2, xb0, xb1 = horz[j]
            lo_y, hi_y = (y1, y2) if y1 < y2 else (y2, y1)
            lo_x = _midpoint_safe(xa0, xb0)
            hi_x = _midpoint_safe(xa1, xb1)
            if not (120.0 <= (hi_x - lo_x) <= 4500.0):
                continue
            if not _has_vertical_side_sorted(vert_sorted, vert_xs, lo_x, lo_y, hi_y, tol_mm):
                continue
            if not _has_vertical_side_sorted(vert_sorted, vert_xs, hi_x, lo_y, hi_y, tol_mm):
                continue
            key = (round(lo_x / 60), round(lo_y / 60), round(hi_x / 60), round(hi_y / 60))
            if key not in seen:
                seen.add(key)
                rects.append(_Rect2D(lo_x, lo_y, hi_x, hi_y))
                if len(rects) >= 60:
                    return rects
    return rects


def _detect_rect_based_signs(
    rects: list[_Rect2D],
    segs: list[tuple[float, float, float, float]],
    circles: list[tuple[float, float, float]],
    arcs: list[tuple[float, float, float]],
    room_poly: Polygon,
) -> list[ArchitecturalSign]:
    """Detect beds, tubs, showers, WCs, office desk grids, conference/dining tables & counters."""
    signs: list[ArchitecturalSign] = []
    area_m2 = room_poly.area / 1_000_000.0

    # 1. Bed + pillow(s) symbol
    if area_m2 >= 6.0:
        for outer in rects:
            if not (820.0 <= outer.short <= 2300.0 and 1720.0 <= outer.long <= 2380.0):
                continue
            pillows = [
                r
                for r in rects
                if r is not outer
                and outer.contains_center(r, margin=20.0)
                and 200.0 <= r.short <= 580.0
                and 320.0 <= r.long <= 920.0
                and r.long < outer.long * 0.55
            ]
            if 1 <= len(pillows) <= 3:
                signs.append(
                    ArchitecturalSign(
                        sign_type="bed_pillows",
                        room_vote=RoomType.BEDROOM,
                        weight=4.0,
                        centroid_mm=Point2D(x_mm=round(outer.cx, 1), y_mm=round(outer.cy, 1)),
                        evidence=(
                            f"bed ({outer.short:.0f}x{outer.long:.0f}mm) + {len(pillows)} pillow(s)"
                        ),
                        furniture_hint="bed",
                    )
                )
                break

    # 2. Wet-room sanitary symbols (shower tray X / drain, bathtub, WC cistern+bowl)
    if area_m2 <= 18.0:
        for r in rects:
            # Shower tray: 680-1280 mm square with diagonal X or drain circle
            if 680.0 <= r.short <= 1280.0 and 680.0 <= r.long <= 1350.0:
                diag_cnt = sum(
                    1
                    for x0, y0, x1, y1 in segs
                    if r.minx - 30 <= (x0 + x1) * 0.5 <= r.maxx + 30
                    and r.miny - 30 <= (y0 + y1) * 0.5 <= r.maxy + 30
                    and abs(x1 - x0) >= 350.0
                    and abs(y1 - y0) >= 350.0
                )
                has_drain = any(
                    r.minx <= cx <= r.maxx and r.miny <= cy <= r.maxy and 20.0 <= cr <= 95.0
                    for cx, cy, cr in circles
                )
                if diag_cnt >= 2 or has_drain:
                    signs.append(
                        ArchitecturalSign(
                            sign_type="shower_tray_x",
                            room_vote=RoomType.BATHROOM,
                            weight=3.9,
                            centroid_mm=Point2D(x_mm=round(r.cx, 1), y_mm=round(r.cy, 1)),
                            evidence="shower tray symbol",
                            fixture_hint="shower_tray",
                        )
                    )
                    break

        for r in rects:
            # Bathtub: 1380-1980 x 600-980 mm with inner rounded contour or end arc
            if 600.0 <= r.short <= 980.0 and 1380.0 <= r.long <= 1980.0:
                has_inner = any(
                    inner is not r
                    and r.contains_center(inner, margin=10.0)
                    and inner.long >= r.long * 0.65
                    and inner.short >= r.short * 0.55
                    and inner.long < r.long - 40.0
                    for inner in rects
                )
                has_end_arc = any(
                    r.minx <= ax <= r.maxx and r.miny <= ay <= r.maxy and 200.0 <= ar <= 480.0
                    for ax, ay, ar in arcs
                )
                if has_inner or has_end_arc:
                    signs.append(
                        ArchitecturalSign(
                            sign_type="bathtub_symbol",
                            room_vote=RoomType.BATHROOM,
                            weight=4.0,
                            centroid_mm=Point2D(x_mm=round(r.cx, 1), y_mm=round(r.cy, 1)),
                            evidence="bathtub contour symbol",
                            fixture_hint="bathtub",
                        )
                    )
                    break

        # WC cistern + bowl pair
        bowls = [(x, y, rad) for x, y, rad in (*circles, *arcs) if 120.0 <= rad <= 265.0]
        cisterns = [r for r in rects if 100.0 <= r.short <= 280.0 and 280.0 <= r.long <= 580.0]
        for cist in cisterns:
            if any(math.hypot(bx - cist.cx, by - cist.cy) <= 460.0 for bx, by, _ in bowls):
                signs.append(
                    ArchitecturalSign(
                        sign_type="wc_symbol",
                        room_vote=RoomType.WC,
                        weight=3.7,
                        centroid_mm=Point2D(x_mm=round(cist.cx, 1), y_mm=round(cist.cy, 1)),
                        evidence="WC cistern + bowl symbol",
                        fixture_hint="wc",
                    )
                )
                break

    # 3. Office workstation desk grid (>= 3 similar desk rects)
    if area_m2 >= 12.0:
        desks = [r for r in rects if 550.0 <= r.short <= 960.0 and 1050.0 <= r.long <= 2050.0]
        if len(desks) >= 3:
            c = room_poly.centroid
            signs.append(
                ArchitecturalSign(
                    sign_type="office_desk_array",
                    room_vote=RoomType.OPEN_OFFICE,
                    weight=3.5,
                    centroid_mm=Point2D(x_mm=round(c.x, 1), y_mm=round(c.y, 1)),
                    evidence=f"{len(desks)} workstation desks",
                )
            )

    # 4. Conference / dining table flanked by >=4 chairs
    chairs = [r for r in rects if 300.0 <= r.short <= 580.0 and 300.0 <= r.long <= 620.0]
    if len(chairs) >= 4:
        for tbl in rects:
            if not (720.0 <= tbl.short <= 1850.0 and 1600.0 <= tbl.long <= 6500.0):
                continue
            near_chairs = sum(
                1
                for ch in chairs
                if ch is not tbl
                and not tbl.contains_center(ch, margin=-40.0)
                and (tbl.minx - 750.0) <= ch.cx <= (tbl.maxx + 750.0)
                and (tbl.miny - 750.0) <= ch.cy <= (tbl.maxy + 750.0)
            )
            if near_chairs >= 6:
                signs.append(
                    ArchitecturalSign(
                        sign_type="conference_table",
                        room_vote=RoomType.MEETING_ROOM,
                        weight=3.4,
                        centroid_mm=Point2D(x_mm=round(tbl.cx, 1), y_mm=round(tbl.cy, 1)),
                        evidence=f"conference table + {near_chairs} chairs",
                        furniture_hint="dining_table",
                    )
                )
                break
            if near_chairs >= 4:
                signs.append(
                    ArchitecturalSign(
                        sign_type="dining_table",
                        room_vote=RoomType.LIVING_ROOM,
                        weight=2.7,
                        centroid_mm=Point2D(x_mm=round(tbl.cx, 1), y_mm=round(tbl.cy, 1)),
                        evidence=f"dining table + {near_chairs} chairs",
                        furniture_hint="dining_table",
                    )
                )
                break

    # 5. Kitchen counter / worktop strip along room perimeter wall
    if 4.5 <= area_m2 <= 32.0:
        for r in rects:
            if 500.0 <= r.short <= 720.0 and r.long >= 1750.0:
                dist_wall = float(room_poly.exterior.distance(Point(r.cx, r.cy)))
                if dist_wall <= r.short * 0.85:
                    signs.append(
                        ArchitecturalSign(
                            sign_type="kitchen_counter",
                            room_vote=RoomType.KITCHEN,
                            weight=2.1,
                            centroid_mm=Point2D(x_mm=round(r.cx, 1), y_mm=round(r.cy, 1)),
                            evidence=f"perimeter worktop ({r.long:.0f}x{r.short:.0f}mm)",
                            furniture_hint="kitchen_counter",
                        )
                    )
                    break

    return signs


def _fit_circle_3pts(
    p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float]
) -> tuple[float, float, float] | None:
    """Return circumcircle `(cx, cy, r)` of three non-collinear 2D points, or None."""
    x1, y1 = p1
    x2, y2 = p2
    x3, y3 = p3
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-3:
        return None
    sq1 = x1 * x1 + y1 * y1
    sq2 = x2 * x2 + y2 * y2
    sq3 = x3 * x3 + y3 * y3
    cx = (sq1 * (y2 - y3) + sq2 * (y3 - y1) + sq3 * (y1 - y2)) / d
    cy = (sq1 * (x3 - x2) + sq2 * (x1 - x3) + sq3 * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    if not math.isfinite(r):
        return None
    return (cx, cy, r)


def _infer_polyline_arcs_from_segs(
    segs: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float]]:
    """Recover flattened circular/elliptical arcs (WC bowls, basins, tubs) from polyline chords.

    PDF vector exports flatten Bezier curves into short connected straight chords. Chaining
    >=4 consecutive equal-ish chords (30-260 mm) turning monotonically by 10°-62° per vertex
    recovers `(cx, cy, r)` sanitary arcs (`105 <= r <= 500 mm`) for `_detect_rect_based_signs`.
    """
    chords: list[tuple[float, float, float, float, float]] = []
    for x0, y0, x1, y1 in segs:
        ln = math.hypot(x1 - x0, y1 - y0)
        if 30.0 <= ln <= 260.0:
            chords.append((x0, y0, x1, y1, ln))
            if len(chords) >= 220:
                break
    if len(chords) < 4:
        return []

    # Merge coincident endpoints (<=12 mm) into a small vertex adjacency graph
    verts: list[tuple[float, float]] = []
    adj: list[list[tuple[int, int]]] = []

    def _node_id(x: float, y: float) -> int:
        for idx, (vx, vy) in enumerate(verts):
            if abs(vx - x) <= 12.0 and abs(vy - y) <= 12.0:
                return idx
        verts.append((x, y))
        adj.append([])
        return len(verts) - 1

    for e_idx, (x0, y0, x1, y1, _ln) in enumerate(chords):
        u = _node_id(x0, y0)
        v = _node_id(x1, y1)
        if u != v:
            adj[u].append((v, e_idx))
            adj[v].append((u, e_idx))

    used_edges: set[int] = set()
    recovered: list[tuple[float, float, float]] = []

    # Prefer open arc endpoints (degree 1) first so semicircles trace end-to-end cleanly
    start_nodes = [i for i in range(len(verts)) if len(adj[i]) == 1] + [
        i for i in range(len(verts)) if len(adj[i]) == 2
    ]
    for s_node in start_nodes:
        for nxt, e0 in adj[s_node]:
            if e0 in used_edges:
                continue
            chain_nodes = [s_node, nxt]
            chain_edges = [e0]
            turn_sign = 0
            cur = nxt
            prev_len = chords[e0][4]
            while len(chain_edges) < 24:
                vx0, vy0 = verts[chain_nodes[-2]]
                vx1, vy1 = verts[cur]
                dx0, dy0 = vx1 - vx0, vy1 - vy0
                best_step: tuple[int, int, float, int] | None = None
                for cand_n, cand_e in adj[cur]:
                    if cand_e in used_edges or cand_e in chain_edges:
                        continue
                    cln = chords[cand_e][4]
                    if not (0.60 <= cln / max(prev_len, 1.0) <= 1.65):
                        continue
                    vx2, vy2 = verts[cand_n]
                    dx1, dy1 = vx2 - vx1, vy2 - vy1
                    n0 = math.hypot(dx0, dy0)
                    n1 = math.hypot(dx1, dy1)
                    if n0 < 1.0 or n1 < 1.0:
                        continue
                    cos_a = max(-1.0, min(1.0, (dx0 * dx1 + dy0 * dy1) / (n0 * n1)))
                    ang_deg = math.degrees(math.acos(cos_a))
                    if not (10.0 <= ang_deg <= 62.0):
                        continue
                    cross = dx0 * dy1 - dy0 * dx1
                    sgn = 1 if cross > 0.0 else -1
                    if turn_sign != 0 and sgn != turn_sign:
                        continue
                    best_step = (cand_n, cand_e, cln, sgn)
                    break
                if best_step is None:
                    break
                cand_n, cand_e, cln, sgn = best_step
                turn_sign = sgn
                chain_nodes.append(cand_n)
                chain_edges.append(cand_e)
                prev_len = cln
                cur = cand_n
                if cur == s_node:
                    break

            if len(chain_edges) < 4:
                continue
            pts = [verts[n] for n in chain_nodes]
            fit = _fit_circle_3pts(pts[0], pts[len(pts) // 2], pts[-1])
            if fit is None:
                continue
            cx, cy, r = fit
            if not (105.0 <= r <= 500.0):
                continue
            tol = max(35.0, 0.25 * r)
            if all(abs(math.hypot(px - cx, py - cy) - r) <= tol for px, py in pts):
                used_edges.update(chain_edges)
                if not any(math.hypot(cx - ax, cy - ay) <= 80.0 for ax, ay, _ in recovered):
                    recovered.append((cx, cy, r))
    return recovered


def detect_room_vector_signs(
    room_poly: Polygon,
    *,
    lines: list[tuple[Point2D, Point2D]],
    arcs: list[tuple[Point2D, float, float, float]] | None = None,
    circles: list[tuple[Point2D, float]] | None = None,
) -> list[ArchitecturalSign]:
    """Run all geometric architectural sign detectors on primitives inside one room polygon."""
    minx, miny, maxx, maxy = room_poly.bounds
    prep_room = prep(room_poly)
    prep_wall_flush = prep(room_poly.buffer(70.0))
    prep_notch = prep(room_poly.buffer(230.0).intersection(room_poly.convex_hull.buffer(70.0)))
    pad = 120.0
    in_segs: list[tuple[float, float, float, float]] = []
    for p0, p1 in lines:
        mx = _midpoint_safe(p0.x_mm, p1.x_mm)
        my = _midpoint_safe(p0.y_mm, p1.y_mm)
        if not (minx - pad <= mx <= maxx + pad and miny - pad <= my <= maxy + pad):
            continue
        mid_pt = Point(mx, my)
        if prep_room.contains(mid_pt):
            in_segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm))
        else:
            seg_len = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
            if (seg_len <= 2200.0 and prep_wall_flush.contains(mid_pt)) or (
                seg_len <= 600.0 and prep_notch.contains(mid_pt)
            ):
                in_segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm))
        if len(in_segs) >= 450:
            break

    in_circles: list[tuple[float, float, float]] = []
    for c_pt, rad in circles or ():
        if (
            minx - pad <= c_pt.x_mm <= maxx + pad
            and miny - pad <= c_pt.y_mm <= maxy + pad
            and prep_room.contains(Point(c_pt.x_mm, c_pt.y_mm))
        ):
            in_circles.append((c_pt.x_mm, c_pt.y_mm, rad))

    in_arcs: list[tuple[float, float, float]] = []
    for a_pt, rad, _sa, _ea in arcs or ():
        if (
            minx - pad <= a_pt.x_mm <= maxx + pad
            and miny - pad <= a_pt.y_mm <= maxy + pad
            and prep_room.contains(Point(a_pt.x_mm, a_pt.y_mm))
        ):
            in_arcs.append((a_pt.x_mm, a_pt.y_mm, rad))

    if not in_arcs and not in_circles and len(in_segs) >= 4:
        in_arcs = _infer_polyline_arcs_from_segs(in_segs)

    signs: list[ArchitecturalSign] = []
    stair_sign = _detect_stair_treads(in_segs, room_poly)
    if stair_sign is not None:
        signs.append(stair_sign)
    lift_sign = _detect_lift_shaft_x(in_segs, room_poly)
    if lift_sign is not None:
        signs.append(lift_sign)
    hob_sign = _detect_kitchen_hob(in_circles)
    if hob_sign is not None:
        signs.append(hob_sign)

    if len(in_segs) >= 4:
        rects = _extract_axis_rectangles(in_segs)
        if rects:
            signs.extend(_detect_rect_based_signs(rects, in_segs, in_circles, in_arcs, room_poly))

    return signs


def extract_wet_room_vector_fixtures(
    room_poly: Polygon,
    *,
    lines: list[tuple[Point2D, Point2D]],
    door_points: list[Point] | None = None,
) -> list[tuple[Literal["bathtub", "shower_tray"], Polygon]]:
    """Recover drawn bathtub or shower tray polygons inside a wet room from raw vector lines.

    Handles both (1) closed 4-sided fixture rectangles and (2) wall-to-wall alcove / L-corner
    kerb or glass-screen divider lines bounding a rectangular bathtub (1300-2150 x 600-1050 mm)
    or shower tray (680-1350 x 680-1350 mm), while rejecting doorway entry zones.
    """
    area_m2 = room_poly.area / 1_000_000.0
    if not (1.5 <= area_m2 <= 22.0):
        return []

    minx, miny, maxx, maxy = room_poly.bounds
    pad = 100.0
    padded = room_poly.buffer(95.0)
    prep_padded = prep(padded)
    prep_room = prep(room_poly)
    in_segs: list[tuple[float, float, float, float]] = []
    dividers: list[LineString] = []
    for p0, p1 in lines:
        if (
            max(p0.x_mm, p1.x_mm) < minx - pad
            or min(p0.x_mm, p1.x_mm) > maxx + pad
            or max(p0.y_mm, p1.y_mm) < miny - pad
            or min(p0.y_mm, p1.y_mm) > maxy + pad
        ):
            continue
        ln = math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm)
        if ln < 120.0:
            continue
        pt0 = Point(p0.x_mm, p0.y_mm)
        pt1 = Point(p1.x_mm, p1.y_mm)
        if not (prep_padded.contains(pt0) and prep_padded.contains(pt1)):
            continue
        in_segs.append((p0.x_mm, p0.y_mm, p1.x_mm, p1.y_mm))
        if ln >= 620.0:
            mid = Point(_midpoint_safe(p0.x_mm, p1.x_mm), _midpoint_safe(p0.y_mm, p1.y_mm))
            if prep_room.contains(mid) and float(room_poly.exterior.distance(mid)) >= 220.0:
                dividers.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
        if len(in_segs) >= 450:
            break

    doors_chk = door_points or []

    def _hits_door(poly: Polygon) -> bool:
        buf = poly.buffer(120.0)
        return any(buf.contains(dp) for dp in doors_chk)

    candidates: list[tuple[Literal["bathtub", "shower_tray"], Polygon]] = []

    # Step 1: Closed axis-aligned fixture rectangles hugging a bathroom wall
    if len(in_segs) >= 4:
        for r in _extract_axis_rectangles(in_segs):
            rbox = shapely_box(r.minx, r.miny, r.maxx, r.maxy)
            if rbox.area > room_poly.area * 0.58 or rbox.area < 450_000.0:
                continue
            if float(room_poly.exterior.distance(Point(r.cx, r.cy))) > r.short * 0.72:
                continue
            if _hits_door(rbox):
                continue
            if 580.0 <= r.short <= 1050.0 and 1350.0 <= r.long <= 2050.0:
                candidates.append(("bathtub", rbox))
            elif 680.0 <= r.short <= 1300.0 and 680.0 <= r.long <= 1350.0:
                candidates.append(("shower_tray", rbox))

    # Step 2: Wall-to-wall alcove / L-corner shower or tub partition lines
    if not candidates and dividers:
        try:
            merged = unary_union([room_poly.exterior, *dividers[:40]])
            noded = unary_union(snap(merged, merged, 45.0))
            sub_polys = [p for p in polygonize(noded) if isinstance(p, Polygon) and p.is_valid]
        except GEOSException:
            sub_polys = []

        prep_buf40 = prep(room_poly.buffer(40.0))
        for sp in sub_polys:
            if not (480_000.0 <= sp.area <= room_poly.area * 0.58):
                continue
            if not prep_buf40.contains(sp.representative_point()):
                continue
            mrr = sp.minimum_rotated_rectangle
            if (sp.area / max(mrr.area, 1.0)) < 0.85:
                continue
            if _hits_door(sp):
                continue
            sminx, sminy, smaxx, smaxy = sp.bounds
            short_d, long_d = sorted((smaxx - sminx, smaxy - sminy))
            if 620.0 <= short_d <= 1050.0 and 1300.0 <= long_d <= 2150.0:
                candidates.append(("bathtub", sp))
            elif 680.0 <= short_d <= 1300.0 and 680.0 <= long_d <= 1350.0:
                candidates.append(("shower_tray", sp))

    if not candidates:
        return []

    # Prioritize bathtubs over shower trays, then tightest standard alcove; deduplicate overlaps
    candidates.sort(key=lambda item: (0 if item[0] == "bathtub" else 1, item[1].area))
    selected: list[tuple[Literal["bathtub", "shower_tray"], Polygon]] = []
    for ftype, fpoly in candidates:
        if any(
            fpoly.intersects(ep) and fpoly.intersection(ep).area >= min(fpoly.area, ep.area) * 0.30
            for _, ep in selected
        ):
            continue
        selected.append((ftype, fpoly))
        if len(selected) >= 2:
            break
    return selected
