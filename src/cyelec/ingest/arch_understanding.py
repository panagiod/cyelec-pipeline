"""Unified architectural spatial understanding, topology graph & multi-signal room reasoner.

Combines architectural domain knowledge across ALL ingestion formats (DXF, DWG, IFC,
Vector PDF, Scanned PDF):
1. Whole-building typology inference (residential vs office/clinic/school/restaurant/workshop)
   so commercial/hospital/restaurant plans NEVER receive spurious residential bedroom guesses.
2. Per-floor spatial & door-connectivity graph (door neighbors, wall adjacency across double
   masonry cavities, exterior envelope exposure, window daylight count, wet-wall stack alignment).
3. Multi-signal evidence fusion prioritizing explicit architect labels (0% golden drift),
   followed by architectural sign/symbol evidence (stairs, lift X, fixtures, beds, hobs, desks),
   followed by iterative architectural topology propagation.
"""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Literal

from shapely.geometry import Point, Polygon
from shapely.ops import unary_union

from cyelec.ingest.arch_symbols import ArchitecturalSign
from cyelec.models.building import (
    DoorOpening,
    FurnitureItem,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    WindowOpening,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import StandardsBundle, normalize_label

BuildingContext = Literal[
    "residential",
    "commercial_office",
    "clinical_medical",
    "educational",
    "hospitality_food",
    "industrial_workshop",
]

_WET_STACK_TYPES: frozenset[RoomType] = frozenset(
    {
        RoomType.BATHROOM,
        RoomType.ENSUITE,
        RoomType.WC,
        RoomType.KITCHEN,
        RoomType.KITCHEN_LIVING,
        RoomType.UTILITY,
    }
)

_CONTEXT_KEYWORDS: tuple[tuple[BuildingContext, tuple[str, ...]], ...] = (
    (
        "clinical_medical",
        ("dental", "clinic", "hospital", "medical", "surgery", "health", "patient", "pharmacy"),
    ),
    (
        "educational",
        (
            "school",
            "classroom",
            "campus",
            "university",
            "college",
            "fleharty",
            "wilson",
            "teaching",
        ),
    ),
    (
        "hospitality_food",
        ("restaurant", "cafe", "bistro", "bakery", "hotel", "banquet", "bar", "pub", "canteen"),
    ),
    (
        "industrial_workshop",
        ("workshop", "makerspace", "warehouse", "factory", "industrial", "depot", "hangar"),
    ),
    (
        "commercial_office",
        ("office", "commercial", "institute", "corporate", "hq", "workplace", "hub", "tower"),
    ),
    (
        "residential",
        ("house", "villa", "apartment", "apt", "bhk", "flat", "home", "res", "duplex", "studio"),
    ),
)


@dataclass
class _RoomTopo:
    """Computed geometric & graph-topological properties of one room on its floor."""

    room_id: str
    area_m2: float
    min_width_m: float
    max_width_m: float
    aspect_ratio: float
    compactness: float
    exterior_ratio: float
    window_count: int = 0
    touching_doors: int = 0
    door_neighbors: set[str] = field(default_factory=set)
    wall_neighbors: set[str] = field(default_factory=set)


_DOC_CONTEXT_PATTERNS: tuple[tuple[BuildingContext, re.Pattern[str]], ...] = (
    (
        "clinical_medical",
        re.compile(r"\b(?:dental|clinic|hospital|medical|surgery|cbct|examination\s+room)\b"),
    ),
    (
        "educational",
        re.compile(
            r"\b(?:classroom|wildlife\s+lab|lecture\s+hall|primary\s+school|school|campus)\b"
        ),
    ),
    (
        "hospitality_food",
        re.compile(r"\b(?:restaurant|bistro|banquet|cafeteria|canteen|commercial\s+kitchen)\b"),
    ),
    (
        "industrial_workshop",
        re.compile(r"\b(?:makerspace|warehouse|factory|workshop|loading\s+bay|hangar)\b"),
    ),
)


def infer_building_context(
    rooms: list[Room],
    locked_room_ids: set[str],
    signs_by_room: dict[str, list[ArchitecturalSign]],
    source_hint: str = "",
    extra_doc_texts: list[str] | None = None,
) -> BuildingContext:
    """Infer whole-building architectural typology from labels, signs, doc text & project hint."""
    votes: Counter[BuildingContext] = Counter()

    # 1. Explicit high-confidence room types carry strongest signal
    for r in rooms:
        if r.id not in locked_room_ids:
            continue
        t = r.normalized_type
        lbl = normalize_label(r.raw_label)
        if any(
            k in lbl for k in ("surgery", "dental", "exam", "treatment", "clinic", "cbct", "dtr")
        ):
            votes["clinical_medical"] += 4
        elif any(k in lbl for k in ("classroom", "teaching", "wildlife lab", "lecture")):
            votes["educational"] += 4
        elif any(k in lbl for k in ("cafe", "restaurant", "banquet", "bistro", "bar")):
            votes["hospitality_food"] += 4
        elif t == RoomType.WAREHOUSE:
            votes["industrial_workshop"] += 3
        elif t in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM, RoomType.SERVER_ROOM):
            votes["commercial_office"] += 2
        elif t == RoomType.RETAIL_FLOOR:
            votes["hospitality_food"] += 2
        elif t in (RoomType.MASTER_BEDROOM, RoomType.BEDROOM, RoomType.KITCHEN_LIVING):
            votes["residential"] += 3
        elif t in (RoomType.LIVING_ROOM, RoomType.ENSUITE):
            votes["residential"] += 1

    # 2. Architectural symbols/blocks reinforce typology
    for signs in signs_by_room.values():
        for s in signs:
            if s.sign_type in (
                "block_office_desk",
                "block_reception",
                "office_desk_array",
                "block_conference",
                "conference_table",
            ):
                votes["commercial_office"] += 2
            elif s.sign_type == "block_workshop":
                votes["industrial_workshop"] += 3
            elif s.sign_type in ("block_bed", "bed_pillows"):
                votes["residential"] += 2
            elif s.sign_type == "block_sofa_tv":
                votes["residential"] += 1

    # 3. Drawing-wide institutional annotations (title blocks or unenclosed 'Classroom'/'Surgery')
    if extra_doc_texts:
        seen_doc: set[str] = set()
        for raw_txt in extra_doc_texts:
            norm_txt = normalize_label(raw_txt.replace("\n", " "))
            if not norm_txt or len(norm_txt) > 120 or norm_txt in seen_doc:
                continue
            seen_doc.add(norm_txt)
            for ctx, pat in _DOC_CONTEXT_PATTERNS:
                if pat.search(norm_txt):
                    votes[ctx] += 4
                    break

    # 4. Project / filename hint breaks ties cleanly when text labels are absent (e.g. outlined PDF)
    norm_hint = normalize_label(source_hint.replace("_", " ").replace("-", " "))
    if norm_hint:
        for ctx, kws in _CONTEXT_KEYWORDS:
            if any(kw in norm_hint for kw in kws):
                votes[ctx] += 5
                break

    if not votes:
        return "residential"
    return votes.most_common(1)[0][0]


def _compute_floor_topology(
    floor_rooms: list[Room],
    room_polys: dict[str, Polygon],
    doors: list[DoorOpening],
    windows: list[WindowOpening],
) -> dict[str, _RoomTopo]:
    """Compute exterior exposure, daylight windows, door graph & wall adjacency on one floor."""
    polys: list[tuple[str, Polygon]] = [
        (r.id, room_polys[r.id]) for r in floor_rooms if r.id in room_polys
    ]
    if not polys:
        return {}

    union_geom = unary_union([p for _, p in polys])
    outer_buf = union_geom.boundary.buffer(160.0)

    topo: dict[str, _RoomTopo] = {}
    bboxes: list[tuple[str, tuple[float, float, float, float]]] = []
    for rid, poly in polys:
        bx0, by0, bx1, by1 = poly.bounds
        bboxes.append((rid, (bx0, by0, bx1, by1)))
        area_m2 = max(0.01, float(poly.area) / 1_000_000.0)
        perim_m = max(0.1, float(poly.length) / 1000.0)
        mrr = poly.minimum_rotated_rectangle
        if isinstance(mrr, Polygon):
            rc = list(mrr.exterior.coords)
            if len(rc) >= 4:
                e1 = math.hypot(rc[1][0] - rc[0][0], rc[1][1] - rc[0][1]) / 1000.0
                e2 = math.hypot(rc[2][0] - rc[1][0], rc[2][1] - rc[1][1]) / 1000.0
                min_w, max_w = min(e1, e2), max(e1, e2)
            else:
                min_w = min(bx1 - bx0, by1 - by0) / 1000.0
                max_w = max(bx1 - bx0, by1 - by0) / 1000.0
        else:
            min_w = min(bx1 - bx0, by1 - by0) / 1000.0
            max_w = max(bx1 - bx0, by1 - by0) / 1000.0

        min_w = max(0.1, min_w)
        max_w = max(min_w, max_w)
        compact = (4.0 * math.pi * area_m2) / (perim_m * perim_m)
        ext_len = float(poly.exterior.intersection(outer_buf).length)
        ext_ratio = min(1.0, ext_len / max(float(poly.length), 1.0))
        topo[rid] = _RoomTopo(
            room_id=rid,
            area_m2=area_m2,
            min_width_m=min_w,
            max_width_m=max_w,
            aspect_ratio=max_w / min_w,
            compactness=compact,
            exterior_ratio=ext_ratio,
        )

    # Wall adjacency (tolerate up to 380 mm double-wall cavity between adjacent rooms)
    n = len(polys)
    if n <= 160:
        for i in range(n):
            rid_i, pi = polys[i]
            bx0, by0, bx1, by1 = bboxes[i][1]
            for j in range(i + 1, n):
                rid_j, pj = polys[j]
                cx0, cy0, cx1, cy1 = bboxes[j][1]
                if cx0 > bx1 + 420.0 or cx1 < bx0 - 420.0 or cy0 > by1 + 420.0 or cy1 < by0 - 420.0:
                    continue
                if float(pi.distance(pj)) <= 380.0:
                    shared = float(pi.exterior.intersection(pj.buffer(380.0)).length)
                    if shared >= 350.0:
                        topo[rid_i].wall_neighbors.add(rid_j)
                        topo[rid_j].wall_neighbors.add(rid_i)

    # Door connectivity graph (bbox-prefiltered)
    for d in doors:
        hx, hy = d.hinge.x_mm, d.hinge.y_mm
        rad = math.radians(d.angle_deg)
        mx = hx + 0.5 * d.width_mm * math.cos(rad)
        my = hy + 0.5 * d.width_mm * math.sin(rad)
        hpt = Point(hx, hy)
        mid_pt = Point(mx, my)
        dmin_x, dmax_x = min(hx, mx) - 450.0, max(hx, mx) + 450.0
        dmin_y, dmax_y = min(hy, my) - 450.0, max(hy, my) + 450.0
        touching: list[str] = []
        for idx, (rid, poly) in enumerate(polys):
            if d.room_id == rid:
                touching.append(rid)
                continue
            bx0, by0, bx1, by1 = bboxes[idx][1]
            if dmax_x < bx0 or dmin_x > bx1 or dmax_y < by0 or dmin_y > by1:
                continue
            if float(poly.distance(hpt)) <= 420.0 or float(poly.distance(mid_pt)) <= 420.0:
                touching.append(rid)
        for rid in touching:
            topo[rid].touching_doors += 1
        if len(touching) >= 2:
            for a in touching:
                for b in touching:
                    if a != b:
                        topo[a].door_neighbors.add(b)

    # Window daylight count (bbox-prefiltered)
    for win in windows:
        if win.room_id in topo:
            topo[win.room_id].window_count += 1
            continue
        wx = (win.start.x_mm + win.end.x_mm) * 0.5
        wy = (win.start.y_mm + win.end.y_mm) * 0.5
        wpt = Point(wx, wy)
        for idx, (rid, poly) in enumerate(polys):
            bx0, by0, bx1, by1 = bboxes[idx][1]
            if wx < bx0 - 350.0 or wx > bx1 + 350.0 or wy < by0 - 350.0 or wy > by1 + 350.0:
                continue
            if float(poly.distance(wpt)) <= 320.0:
                topo[rid].window_count += 1
                break

    return topo


def _apply_room_promotion(
    room: Room,
    new_type: RoomType,
    new_label: str,
    std: StandardsBundle,
    flags: list[ReviewFlag],
    *,
    flag_code: str,
    flag_category: Literal["geometry", "bs7671"],
    flag_message: str,
) -> None:
    """Apply inferred architectural classification and synchronize room template flags."""
    rt = std.room_templates.rooms[new_type]
    room.normalized_type = new_type
    room.raw_label = new_label
    room.is_wet_room = rt.is_wet_room or room.is_wet_room
    room.is_outdoor = rt.is_outdoor
    room.ambient_temp_c = std.eac_rules.ambient_defaults_c.roof_outdoor_c if rt.is_outdoor else None
    if room.detection_confidence == "low":
        room.detection_confidence = "medium"

    flags[:] = [
        f
        for f in flags
        if not (
            f.code in ("ROOM_LABEL_MISSING", "AMBIGUOUS_ROOM_LABEL")
            and f"Room {room.id} " in f.message
        )
    ]
    flags.append(
        ReviewFlag(
            code=flag_code,
            severity=ReviewSeverity.INFO,
            category=flag_category,
            message=flag_message,
            requires_etek_signoff=False,
        )
    )


def _attach_sign_derived_items(
    room: Room,
    signs: list[ArchitecturalSign],
) -> None:
    """Attach fixture/furniture items inferred from geometric signs when missing."""
    existing_fixt = {fx.fixture_type for fx in room.fixtures}
    existing_furn = {fn.furniture_type for fn in room.furniture}
    for idx, s in enumerate(signs, start=1):
        cx, cy = s.centroid_mm.x_mm, s.centroid_mm.y_mm
        if s.fixture_hint and s.fixture_hint not in existing_fixt:
            half = 350.0 if s.fixture_hint in ("bathtub", "shower_tray") else 220.0
            room.fixtures.append(
                PlumbingFixture(
                    id=f"SIGN-FIXT-{room.id}-{idx}",
                    room_id=room.id,
                    fixture_type=s.fixture_hint,
                    polygon_mm=[
                        Point2D(x_mm=round(cx - half, 1), y_mm=round(cy - half, 1)),
                        Point2D(x_mm=round(cx + half, 1), y_mm=round(cy - half, 1)),
                        Point2D(x_mm=round(cx + half, 1), y_mm=round(cy + half, 1)),
                        Point2D(x_mm=round(cx - half, 1), y_mm=round(cy + half, 1)),
                    ],
                )
            )
            existing_fixt.add(s.fixture_hint)
            if s.fixture_hint in ("bathtub", "shower_tray"):
                room.is_wet_room = True
        if s.furniture_hint and s.furniture_hint not in existing_furn:
            half = 550.0 if s.furniture_hint in ("bed", "sofa", "dining_table") else 320.0
            room.furniture.append(
                FurnitureItem(
                    id=f"SIGN-FURN-{room.id}-{idx}",
                    room_id=room.id,
                    furniture_type=s.furniture_hint,
                    polygon_mm=[
                        Point2D(x_mm=round(cx - half, 1), y_mm=round(cy - half, 1)),
                        Point2D(x_mm=round(cx + half, 1), y_mm=round(cy - half, 1)),
                        Point2D(x_mm=round(cx + half, 1), y_mm=round(cy + half, 1)),
                        Point2D(x_mm=round(cx - half, 1), y_mm=round(cy + half, 1)),
                    ],
                    centroid_mm=s.centroid_mm,
                )
            )
            existing_furn.add(s.furniture_hint)


def _resolve_room_from_signs(
    room: Room,
    signs: list[ArchitecturalSign],
    context: BuildingContext,
) -> tuple[RoomType, str, str, bool] | None:
    """Fuse weighted architectural signs + fixtures + furniture into a strong RoomType vote."""
    scores: dict[RoomType, float] = defaultdict(float)
    evidences: list[str] = []
    has_wet_fixture = False

    for fx in room.fixtures:
        if fx.fixture_type in ("bathtub", "shower_tray"):
            scores[RoomType.BATHROOM] += 4.5
            evidences.append(str(fx.fixture_type))
            has_wet_fixture = True
        elif fx.fixture_type == "wc":
            scores[RoomType.WC] += 4.0
            evidences.append("wc")
            has_wet_fixture = True
        elif fx.fixture_type == "basin":
            scores[RoomType.BATHROOM] += 1.6
            scores[RoomType.WC] += 1.4
            evidences.append("basin")
        elif fx.fixture_type == "sink":
            scores[RoomType.KITCHEN] += 1.8
            evidences.append("sink")

    for fn in room.furniture:
        if fn.furniture_type == "bed":
            scores[RoomType.BEDROOM] += 4.2
            evidences.append("bed")
        elif fn.furniture_type in ("stove", "fridge"):
            scores[RoomType.KITCHEN] += 4.0
            evidences.append(str(fn.furniture_type))
        elif fn.furniture_type == "kitchen_counter":
            scores[RoomType.KITCHEN] += 2.2
            evidences.append("kitchen_counter")
        elif fn.furniture_type in ("sofa", "tv"):
            scores[RoomType.LIVING_ROOM] += 3.2
            evidences.append(str(fn.furniture_type))
        elif fn.furniture_type == "dining_table":
            scores[RoomType.LIVING_ROOM] += 2.6
            evidences.append("dining_table")

    for s in signs:
        scores[s.room_vote] += s.weight
        evidences.append(s.evidence)
        if s.fixture_hint in ("bathtub", "shower_tray", "wc"):
            has_wet_fixture = True

    if not scores:
        return None

    # Open-plan Kitchen + Living combination inside one large space
    if (
        scores.get(RoomType.KITCHEN, 0.0) >= 3.0
        and scores.get(RoomType.LIVING_ROOM, 0.0) >= 2.5
        and room.area_m2 >= 18.0
    ):
        ev_str = ", ".join(dict.fromkeys(evidences[:4]))
        return RoomType.KITCHEN_LIVING, "Kitchen / Living (inferred)", ev_str, False

    best_type, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score < 2.4:
        return None

    # Respect non-residential context on ambiguous generic tables/sofas
    if best_type == RoomType.LIVING_ROOM and context == "hospitality_food":
        best_type = RoomType.RETAIL_FLOOR
    elif (
        best_type == RoomType.BATHROOM
        and scores.get(RoomType.WC, 0.0) > 0
        and room.area_m2 < 3.2
        and not any(fx.fixture_type in ("bathtub", "shower_tray") for fx in room.fixtures)
    ):
        best_type = RoomType.WC

    pretty_names: dict[RoomType, str] = {
        RoomType.STAIRWELL: "Stairwell",
        RoomType.LIFT_SHAFT: "Lift Shaft",
        RoomType.BATHROOM: "Bathroom",
        RoomType.ENSUITE: "En-Suite",
        RoomType.WC: "WC",
        RoomType.KITCHEN: "Kitchen",
        RoomType.KITCHEN_LIVING: "Kitchen / Living",
        RoomType.MASTER_BEDROOM: "Master Bedroom",
        RoomType.BEDROOM: "Bedroom",
        RoomType.LIVING_ROOM: "Living Room",
        RoomType.OPEN_OFFICE: "Office Space",
        RoomType.MEETING_ROOM: "Meeting Room",
        RoomType.RETAIL_FLOOR: "Retail / Seating Area",
        RoomType.WAREHOUSE: "Workshop / Bay",
        RoomType.UTILITY: "Utility / Laundry",
        RoomType.PLANT_ROOM: "Plant / Mechanical Room",
        RoomType.SERVER_ROOM: "Server / Comms Room",
        RoomType.CORRIDOR: "Corridor / Hall",
        RoomType.VERANDA: "Veranda / Balcony",
        RoomType.STORAGE: "Storage",
    }
    ev_str = ", ".join(dict.fromkeys(evidences[:3]))
    return best_type, f"{pretty_names[best_type]} (inferred)", ev_str, has_wet_fixture


def _infer_room_from_topology(
    room: Room,
    t: _RoomTopo,
    *,
    floor_rooms: list[Room],
    rooms_by_id: dict[str, Room],
    context: BuildingContext,
) -> tuple[RoomType, str, str, str] | None:
    """Infer room function from architectural graph topology, daylight & wet-stack cues."""
    nbrs = t.door_neighbors or t.wall_neighbors
    nbr_types = {rooms_by_id[n].normalized_type for n in nbrs if n in rooms_by_id}
    all_nbrs = t.wall_neighbors | t.door_neighbors
    wall_nbr_types = {rooms_by_id[n].normalized_type for n in all_nbrs if n in rooms_by_id}
    shares_wet_wall = bool(wall_nbr_types & _WET_STACK_TYPES)
    floor_types = {r.normalized_type for r in floor_rooms}
    floor_up = (room.floor or "GF").upper()

    # 1. Circulation hub (>=3 doors) or elongated multi-room spine -> CORRIDOR
    if t.touching_doors >= 3 and t.area_m2 <= 45.0:
        code = (
            "CORRIDOR_INFERRED_FROM_DOORS" if t.area_m2 <= 16.0 else "ROOM_INFERRED_FROM_TOPOLOGY"
        )
        return (
            RoomType.CORRIDOR,
            "Corridor / Hall (inferred)",
            f"serves {t.touching_doors} doorways",
            code,
        )
    if (
        t.aspect_ratio >= 2.2
        and 0.75 <= t.min_width_m <= 2.85
        and (len(all_nbrs) >= 2 or (len(all_nbrs) == 1 and t.exterior_ratio < 0.45))
        and t.area_m2 <= 65.0
    ):
        return (
            RoomType.CORRIDOR,
            "Corridor / Hall (inferred)",
            (
                f"elongated spine ({t.max_width_m:.1f}x{t.min_width_m:.1f}m) "
                f"linking {len(all_nbrs)} room(s)"
            ),
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )
    if len(t.wall_neighbors) >= 4 and t.area_m2 <= 38.0 and t.exterior_ratio <= 0.30:
        return (
            RoomType.CORRIDOR,
            "Corridor / Hall (inferred)",
            f"central interior hub adjoining {len(t.wall_neighbors)} rooms",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 2. Private en-suite off bedroom (residential)
    if (
        context == "residential"
        and 1.6 <= t.area_m2 <= 6.8
        and t.aspect_ratio <= 2.2
        and nbr_types
        and nbr_types <= {RoomType.BEDROOM, RoomType.MASTER_BEDROOM}
    ):
        return (
            RoomType.ENSUITE,
            "En-Suite (inferred)",
            "compact bath accessed exclusively from bedroom",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 3. Compact wet/sanitary room (WC or Bathroom)
    if (
        1.2 <= t.area_m2 <= 3.6
        and t.aspect_ratio <= 2.1
        and (shares_wet_wall or t.exterior_ratio <= 0.38 or t.touching_doors == 1)
    ):
        return (
            RoomType.WC,
            "WC (inferred)",
            "compact sanitary footprint" + (" on plumbing wet wall" if shares_wet_wall else ""),
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )
    if (
        context == "residential"
        and 3.6 < t.area_m2 <= 7.8
        and t.aspect_ratio <= 2.1
        and (shares_wet_wall or t.exterior_ratio <= 0.38 or t.window_count == 0)
        and not floor_up.startswith("B")
    ):
        return (
            RoomType.BATHROOM,
            "Bathroom (inferred)",
            "wet-room footprint" + (" sharing plumbing stack" if shares_wet_wall else ""),
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 4. Protruding exterior veranda / balcony strip (residential / hospitality)
    if (
        context in ("residential", "hospitality_food")
        and t.exterior_ratio >= 0.48
        and 0.85 <= t.min_width_m <= 2.45
        and t.aspect_ratio >= 2.05
        and 3.0 <= t.area_m2 <= 28.0
        and len(all_nbrs) <= 2
    ):
        return (
            RoomType.VERANDA,
            "Veranda / Balcony (inferred)",
            f"exterior perimeter strip ({t.exterior_ratio * 100:.0f}% facade exposure)",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    return _infer_habitable_or_ancillary(
        t,
        floor_rooms=floor_rooms,
        floor_types=floor_types,
        floor_up=floor_up,
        wall_nbr_types=wall_nbr_types,
        shares_wet_wall=shares_wet_wall,
        neighbor_count=len(all_nbrs),
        context=context,
    )


def _infer_habitable_or_ancillary(
    t: _RoomTopo,
    *,
    floor_rooms: list[Room],
    floor_types: set[RoomType],
    floor_up: str,
    wall_nbr_types: set[RoomType],
    shares_wet_wall: bool,
    neighbor_count: int,
    context: BuildingContext,
) -> tuple[RoomType, str, str, str] | None:
    """Infer context-aware habitable rooms, commercial focus pods & compact interior closets."""
    # 5a. Commercial / clinical / educational spaces (>= 4.2 m2)
    if t.area_m2 >= 4.2 and context in ("commercial_office", "clinical_medical", "educational"):
        if 15.0 <= t.area_m2 <= 42.0 and t.exterior_ratio <= 0.18:
            return (
                RoomType.MEETING_ROOM,
                "Meeting Room (inferred)",
                "interior core conference/group footprint",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )
        lbl_map: dict[BuildingContext, tuple[str, str]] = {
            "clinical_medical": (
                "Treatment / Clinical Room (inferred)",
                "Clinic / Treatment Room (inferred)",
            ),
            "educational": (
                "Classroom / Teaching Room (inferred)",
                "Classroom / Study Pod (inferred)",
            ),
            "commercial_office": (
                "Office Space (inferred)",
                "Small Office / Focus Room (inferred)",
            ),
        }
        large_lbl, small_lbl = lbl_map[context]
        return (
            RoomType.OPEN_OFFICE,
            large_lbl if t.area_m2 >= 7.0 else small_lbl,
            f"{context.replace('_', ' ')} room ({t.area_m2:.1f} m²)",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 5b. Hospitality / retail spaces (>= 4.2 m2)
    if t.area_m2 >= 4.2 and context == "hospitality_food":
        largest_area = max((r.area_m2 for r in floor_rooms), default=t.area_m2)
        if t.area_m2 >= 7.0 and (t.area_m2 >= 0.70 * largest_area or t.exterior_ratio >= 0.30):
            return (
                RoomType.RETAIL_FLOOR,
                "Retail / Seating Area (inferred)",
                "primary hospitality seating footprint",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )
        if RoomType.KITCHEN not in floor_types and 7.5 <= t.area_m2 <= 38.0:
            return (
                RoomType.KITCHEN,
                "Commercial Kitchen (inferred)",
                "back-of-house hospitality service zone",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )
        if t.area_m2 >= 7.0:
            return (
                RoomType.RETAIL_FLOOR,
                "Restaurant / Retail Hall (inferred)",
                "hospitality floor space",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )
        return (
            RoomType.UTILITY,
            "Utility / Prep Room (inferred)",
            f"compact back-of-house service room ({t.area_m2:.1f} m²)",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 5c. Industrial workshop & residential habitable rooms (>= 7.0 m2)
    if t.area_m2 >= 7.0:
        if context == "industrial_workshop":
            if t.area_m2 >= 18.0:
                return (
                    RoomType.WAREHOUSE,
                    "Workshop / Bay (inferred)",
                    f"large workshop bay ({t.area_m2:.1f} m²)",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )
            return (
                RoomType.OPEN_OFFICE,
                "Workroom / Office (inferred)",
                "ancillary workshop office",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )

        if floor_up.startswith("B"):
            if t.area_m2 <= 14.0:
                return (
                    RoomType.UTILITY,
                    "Basement Utility (inferred)",
                    "below-grade utility room",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )
            return None

        if floor_up in ("GF", "MZ", "L1"):
            has_living = bool(floor_types & {RoomType.LIVING_ROOM, RoomType.KITCHEN_LIVING})
            largest_area = max((r.area_m2 for r in floor_rooms), default=t.area_m2)
            if not has_living and t.area_m2 >= 15.0 and t.area_m2 >= 0.85 * largest_area:
                if t.area_m2 >= 26.0 and RoomType.KITCHEN not in floor_types:
                    return (
                        RoomType.KITCHEN_LIVING,
                        "Kitchen / Living (inferred)",
                        f"primary ground-floor open-plan zone ({t.area_m2:.1f} m²)",
                        "ROOM_INFERRED_FROM_TOPOLOGY",
                    )
                return (
                    RoomType.LIVING_ROOM,
                    "Living Room (inferred)",
                    f"primary ground-floor daylighted room ({t.area_m2:.1f} m²)",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )
            if (
                RoomType.KITCHEN not in floor_types
                and RoomType.KITCHEN_LIVING not in floor_types
                and 6.8 <= t.area_m2 <= 15.5
                and (shares_wet_wall or bool(wall_nbr_types & {RoomType.LIVING_ROOM}))
            ):
                return (
                    RoomType.KITCHEN,
                    "Kitchen (inferred)",
                    "ground-floor room adjoining living/wet stack",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )
            if t.area_m2 > 28.0:
                return (
                    RoomType.LIVING_ROOM,
                    "Living / Family Area (inferred)",
                    f"large ground-floor living zone ({t.area_m2:.1f} m²)",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )

        if t.area_m2 >= 7.5 and (
            t.exterior_ratio >= 0.12 or t.window_count > 0 or len(floor_rooms) >= 3
        ):
            if RoomType.MASTER_BEDROOM not in floor_types and t.area_m2 >= 13.5:
                return (
                    RoomType.MASTER_BEDROOM,
                    "Master Bedroom (inferred)",
                    f"largest exterior bedroom footprint ({t.area_m2:.1f} m²)",
                    "ROOM_INFERRED_FROM_TOPOLOGY",
                )
            return (
                RoomType.BEDROOM,
                "Bedroom (inferred)",
                f"daylighted residential bedroom ({t.area_m2:.1f} m²)",
                "ROOM_INFERRED_FROM_TOPOLOGY",
            )

    # 6. Utility room adjoining kitchen (3.5-7.0 m2)
    if 3.5 <= t.area_m2 < 7.0 and bool(
        wall_nbr_types & {RoomType.KITCHEN, RoomType.KITCHEN_LIVING}
    ):
        return (
            RoomType.UTILITY,
            "Utility / Laundry (inferred)",
            "compact service room adjoining kitchen",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    # 7. Compact ancillary closet / riser / store room (<4.2 m2 in multi-room floor)
    if (
        t.area_m2 < 4.2
        and len(floor_rooms) >= 3
        and (t.exterior_ratio <= 0.45 or neighbor_count >= 1)
    ):
        return (
            RoomType.STORAGE,
            "Store / Utility Closet (inferred)",
            f"compact ancillary store/closet footprint ({t.area_m2:.1f} m²)",
            "ROOM_INFERRED_FROM_TOPOLOGY",
        )

    return None


def enhance_rooms_with_arch_understanding(
    *,
    rooms: list[Room],
    room_polys: dict[str, Polygon],
    doors: list[DoorOpening],
    windows: list[WindowOpening],
    signs_by_room: dict[str, list[ArchitecturalSign]],
    locked_room_ids: set[str],
    std: StandardsBundle,
    flags: list[ReviewFlag],
    source_hint: str = "",
    extra_doc_texts: list[str] | None = None,
    allow_topology_inference: bool = True,
) -> BuildingContext:
    """Fuse architectural signs, BIM/CAD elements & spatial topology across unlocked rooms.

    Never alters high-confidence explicitly labelled rooms in `locked_room_ids`.
    Returns the inferred whole-building `BuildingContext`.
    """
    if not rooms:
        return "residential"

    context = infer_building_context(
        rooms,
        locked_room_ids,
        signs_by_room,
        source_hint=source_hint,
        extra_doc_texts=extra_doc_texts,
    )
    rooms_by_id = {r.id: r for r in rooms}
    resolved_ids: set[str] = set(locked_room_ids)

    # Pass 1: Attach sign-derived fixtures/furniture and promote unlocked rooms with strong signs
    for room in rooms:
        signs = signs_by_room.get(room.id, [])
        if signs:
            _attach_sign_derived_items(room, signs)
        if room.id in resolved_ids:
            continue
        sign_res = _resolve_room_from_signs(room, signs, context)
        if sign_res is not None:
            new_type, new_lbl, evidence, is_wet_fixt = sign_res
            flag_code = (
                "WET_ROOM_INFERRED_FROM_FIXTURES"
                if (is_wet_fixt and new_type in (RoomType.BATHROOM, RoomType.ENSUITE, RoomType.WC))
                else "ROOM_INFERRED_FROM_ARCH_SIGNS"
            )
            flag_cat: Literal["geometry", "bs7671"] = (
                "bs7671" if flag_code == "WET_ROOM_INFERRED_FROM_FIXTURES" else "geometry"
            )
            _apply_room_promotion(
                room,
                new_type,
                new_lbl,
                std,
                flags,
                flag_code=flag_code,
                flag_category=flag_cat,
                flag_message=(
                    f"Room {room.id} ({room.area_m2:.2f} m²) inferred as '{new_type.value}' "
                    f"from architectural signs ({evidence})."
                ),
            )
            resolved_ids.add(room.id)

    if not allow_topology_inference:
        return context

    # Re-evaluate building context after strong sign promotions (e.g. desks/beds discovered)
    context = infer_building_context(
        rooms,
        resolved_ids,
        signs_by_room,
        source_hint=source_hint,
        extra_doc_texts=extra_doc_texts,
    )

    # Guard: on a single-room residential drawing with zero signs, keep conservative STORAGE
    if len(rooms) == 1 and context == "residential":
        return context

    # Pass 2: Iterative per-floor architectural topology propagation (2 passes)
    by_floor: dict[str, list[Room]] = defaultdict(list)
    for r in rooms:
        by_floor[r.floor or "GF"].append(r)

    for fl_rooms in by_floor.values():
        if all(r.id in resolved_ids for r in fl_rooms):
            continue
        topo = _compute_floor_topology(fl_rooms, room_polys, doors, windows)
        if not topo:
            continue

        # Order: hubs & large rooms first so they anchor neighbors (corridor, living, bedrooms)
        ordered_rooms = sorted(
            fl_rooms,
            key=lambda r: (
                -(topo[r.id].touching_doors if r.id in topo else 0),
                -r.area_m2,
            ),
        )
        for _iteration in range(2):
            changed = False
            for room in ordered_rooms:
                if room.id in resolved_ids or room.id not in topo:
                    continue
                res = _infer_room_from_topology(
                    room,
                    topo[room.id],
                    floor_rooms=fl_rooms,
                    rooms_by_id=rooms_by_id,
                    context=context,
                )
                if res is None:
                    continue
                new_type, new_lbl, reason, flag_code = res
                _apply_room_promotion(
                    room,
                    new_type,
                    new_lbl,
                    std,
                    flags,
                    flag_code=flag_code,
                    flag_category="geometry",
                    flag_message=(
                        f"Room {room.id} ({room.area_m2:.2f} m²) inferred as '{new_type.value}' "
                        f"via architectural topology ({reason})."
                    ),
                )
                resolved_ids.add(room.id)
                changed = True
            if not changed:
                break

        # Post-pass: refine a bathroom inferred from fixtures into ENSUITE if exclusively off a bed
        for room in fl_rooms:
            if room.id in locked_room_ids or room.normalized_type != RoomType.BATHROOM:
                continue
            t = topo.get(room.id)
            if t is None or room.area_m2 > 6.8:
                continue
            nbrs = t.door_neighbors or t.wall_neighbors
            if nbrs and all(
                rooms_by_id[n].normalized_type in (RoomType.BEDROOM, RoomType.MASTER_BEDROOM)
                for n in nbrs
                if n in rooms_by_id
            ):
                room.normalized_type = RoomType.ENSUITE
                if "(inferred)" in room.raw_label.lower():
                    room.raw_label = "En-Suite (inferred)"

    return context
