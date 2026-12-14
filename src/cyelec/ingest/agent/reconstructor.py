"""Deterministic Parametric CAD Wall-Graph Reconstructor.

Converts semantic VLM room/opening/fixture intents plus exact vector/raster WallAxes into a
watertight, non-overlapping canonical CyElec BuildingModel and clean AutoCAD R2018 DXF.
"""

from __future__ import annotations

import io
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import numpy as np
from scipy import ndimage
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union
from shapely.validation import make_valid

from cyelec.ingest.agent.schemas import SemanticBuildingSpec, SemanticFloorSpec
from cyelec.ingest.agent.snap_axes import CroppedPlanContext, WallAxis
from cyelec.models.building import (
    BuildingModel,
    DistributionBoardAnchor,
    DoorOpening,
    FurnitureItem,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    SubBoardSpec,
    WallSegment,
    WindowOpening,
)
from cyelec.synth.sample_plan import render_building_to_dxf

_WET_ROOM_TYPES: frozenset[RoomType] = frozenset({RoomType.BATHROOM, RoomType.ENSUITE, RoomType.WC})


@dataclass(frozen=True)
class FloorReconstructionDiagnostics:
    """Deterministic geometry & calibration metrics for one reconstructed floor."""

    floor: str
    rooms: int
    area_m2: float
    mm_per_grid_x: float
    mm_per_grid_y: float
    scale_residual_pct: float
    wall_ink_alignment_pct: float
    offset_x_mm: float
    origin_min_x_mm: float
    origin_min_y_mm: float


def calibrate_floor_scale(
    floor_spec: SemanticFloorSpec,
    ctx: CroppedPlanContext,
) -> tuple[float, float, float]:
    """Compute ``(mm_per_grid_x, mm_per_grid_y, residual_pct)`` from printed dims or PDF scale."""
    aspect = ctx.crop_h_px / max(ctx.crop_w_px, 1.0)
    pdf_mm_x: float | None = None
    if floor_spec.explicit_scale_denom and ctx.page_w_pt and ctx.page_h_pt:
        crop_w_pt = ctx.page_w_pt * (ctx.crop_norm[2] - ctx.crop_norm[0]) / 1000.0
        crop_h_pt = ctx.page_h_pt * (ctx.crop_norm[3] - ctx.crop_norm[1]) / 1000.0
        pt_to_mm = 25.4 / 72.0
        pdf_mm_x = (crop_w_pt * pt_to_mm * floor_spec.explicit_scale_denom) / 1000.0
        pdf_mm_y = (crop_h_pt * pt_to_mm * floor_spec.explicit_scale_denom) / 1000.0
        if not floor_spec.calibrations:
            return pdf_mm_x, pdf_mm_y, 0.0

    estimates_x: list[float] = []
    for cal in floor_spec.calibrations:
        dx_px = abs(cal.x2 - cal.x1) / 1000.0 * ctx.crop_w_px
        dy_px = abs(cal.y2 - cal.y1) / 1000.0 * ctx.crop_h_px
        dist_px = math.hypot(dx_px, dy_px)
        if dist_px < 10.0:
            continue
        mm_per_px = (cal.meters * 1000.0) / dist_px
        estimates_x.append(mm_per_px * ctx.crop_w_px / 1000.0)

    if estimates_x:
        med_x = float(np.median(estimates_x))
        if pdf_mm_x is not None and abs(pdf_mm_x - med_x) / max(med_x, 1.0) <= 0.12:
            residual = abs(pdf_mm_x - med_x) / max(pdf_mm_x, 1.0) * 100.0
            return pdf_mm_x, pdf_mm_x * aspect, round(residual, 2)
        spread = (
            float(np.std(estimates_x)) / max(med_x, 1.0) * 100.0 if len(estimates_x) > 1 else 0.0
        )
        return med_x, med_x * aspect, round(spread, 2)

    if pdf_mm_x is not None:
        return pdf_mm_x, pdf_mm_x * aspect, 0.0
    return 15.0, 15.0 * aspect, 99.0


def _snap_edge_to_axis(
    p1: tuple[float, float],
    p2: tuple[float, float],
    axes_v: list[WallAxis],
    axes_h: list[WallAxis],
    snap_tol: float = 22.0,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Snap a near-orthogonal edge onto the strongest overlapping vector/raster WallAxis."""
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = abs(x2 - x1), abs(y2 - y1)
    if dx < 1e-3 and dy < 1e-3:
        return p1, p2

    if dx <= dy * 0.25:
        xc = (x1 + x2) * 0.5
        ymin, ymax = min(y1, y2), max(y1, y2)
        best_v = _pick_best_axis(axes_v, xc, ymin, ymax, snap_tol)
        coord = best_v.coord if best_v is not None else xc
        return (coord, y1), (coord, y2)

    if dy <= dx * 0.25:
        yc = (y1 + y2) * 0.5
        xmin, xmax = min(x1, x2), max(x1, x2)
        best_h = _pick_best_axis(axes_h, yc, xmin, xmax, snap_tol)
        coord = best_h.coord if best_h is not None else yc
        return (x1, coord), (x2, coord)

    return p1, p2


def _pick_best_axis(
    axes: list[WallAxis],
    center: float,
    smin: float,
    smax: float,
    snap_tol: float,
) -> WallAxis | None:
    best: WallAxis | None = None
    best_score = -1.0
    min_ov = max(8.0, (smax - smin) * 0.25)
    for ax in axes:
        dist = abs(ax.coord - center)
        if dist > snap_tol:
            continue
        ov = min(smax, ax.span_max) - max(smin, ax.span_min)
        if ov < min_ov:
            continue
        src_bonus = 2.5 if ax.source == "vector" else 1.0
        score = (ov * src_bonus * (1.0 + math.log1p(max(ax.strength, 0.0)))) / (1.0 + dist * 0.4)
        if score > best_score:
            best_score = score
            best = ax
    return best


def _line_intersection_clamped(
    a1: tuple[float, float],
    a2: tuple[float, float],
    b1: tuple[float, float],
    b2: tuple[float, float],
    fallback: tuple[float, float],
    max_shift: float = 35.0,
) -> tuple[float, float]:
    x1, y1, x2, y2 = a1[0], a1[1], a2[0], a2[1]
    x3, y3, x4, y4 = b1[0], b1[1], b2[0], b2[1]
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-6:
        return ((x2 + x3) * 0.5, (y2 + y3) * 0.5)
    px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / denom
    py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / denom
    if math.hypot(px - fallback[0], py - fallback[1]) > max_shift:
        return fallback
    return (px, py)


def snap_polygon_to_axes(
    poly: list[tuple[float, float]],
    axes_v: list[WallAxis],
    axes_h: list[WallAxis],
    snap_tol: float = 22.0,
) -> list[tuple[float, float]]:
    """Snap room polygon edges to wall axes and re-intersect corners cleanly."""
    n = len(poly)
    if n < 3:
        return poly
    edges = [
        _snap_edge_to_axis(poly[i], poly[(i + 1) % n], axes_v, axes_h, snap_tol) for i in range(n)
    ]
    return [
        _line_intersection_clamped(
            edges[(i - 1) % n][0],
            edges[(i - 1) % n][1],
            edges[i][0],
            edges[i][1],
            poly[i],
            max_shift=snap_tol * 1.4,
        )
        for i in range(n)
    ]


def reconcile_shared_coordinates(
    polys_mm: list[list[tuple[float, float]]],
    tol_mm: float = 190.0,
) -> list[list[tuple[float, float]]]:
    """Lock adjacent room edges within ``tol_mm`` onto exact shared wall centrelines."""
    xs = sorted(p[0] for poly in polys_mm for p in poly)
    ys = sorted(p[1] for poly in polys_mm for p in poly)

    def _cluster_map(vals: list[float]) -> dict[float, float]:
        if not vals:
            return {}
        clusters: list[list[float]] = [[vals[0]]]
        for v in vals[1:]:
            if v - clusters[-1][-1] <= tol_mm:
                clusters[-1].append(v)
            else:
                clusters.append([v])
        mapping: dict[float, float] = {}
        for cl in clusters:
            mean_v = round(sum(cl) / len(cl) / 10.0) * 10.0
            for v in cl:
                mapping[v] = mean_v
        return mapping

    xm = _cluster_map(xs)
    ym = _cluster_map(ys)
    return [[(xm[p[0]], ym[p[1]]) for p in poly] for poly in polys_mm]


def measure_wall_alignment_pct(
    rooms: list[Room],
    f_min_x: float,
    f_min_y: float,
    x_offset_mm: float,
    mm_x: float,
    mm_y: float,
    ctx: CroppedPlanContext,
) -> float:
    """Measure % of reconstructed room edges falling within ±10 px of real structural wall ink."""
    if ctx.wall_mask is None:
        return 0.0
    dilated = ndimage.binary_dilation(ctx.wall_mask, iterations=10)
    h, w = dilated.shape
    hits = 0
    total = 0
    for r in rooms:
        pts = r.polygon_mm
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            n_samp = max(4, int(math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm) / 250.0))
            for k in range(n_samp):
                t = k / n_samp
                mx = a.x_mm + (b.x_mm - a.x_mm) * t - x_offset_mm + f_min_x
                my = a.y_mm + (b.y_mm - a.y_mm) * t + f_min_y
                px = round((mx / max(mm_x, 1e-6)) / 1000.0 * w)
                py = round((1000.0 - my / max(mm_y, 1e-6)) / 1000.0 * h)
                if 0 <= px < w and 0 <= py < h:
                    total += 1
                    if dilated[py, px]:
                        hits += 1
    return round(100.0 * hits / max(total, 1), 1)


def _deduplicate_floor_walls(
    floor_rooms: list[Room],
    room_polys: list[Polygon],
    start_wall_idx: int,
) -> tuple[list[WallSegment], list[LineString]]:
    outer_boundary = unary_union(room_polys).boundary
    seen: set[tuple[int, int, int, int]] = set()
    walls: list[WallSegment] = []
    lines: list[LineString] = []
    idx = start_wall_idx
    for r in floor_rooms:
        pts = r.polygon_mm
        for i in range(len(pts)):
            a, b = pts[i], pts[(i + 1) % len(pts)]
            if math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm) < 150.0:
                continue
            k1 = (round(a.x_mm / 50), round(a.y_mm / 50), round(b.x_mm / 50), round(b.y_mm / 50))
            key = min(k1, (k1[2], k1[3], k1[0], k1[1]))
            if key in seen:
                continue
            seen.add(key)
            ls = LineString([(a.x_mm, a.y_mm), (b.x_mm, b.y_mm)])
            is_ext = outer_boundary.distance(ls.interpolate(0.5, normalized=True)) < 60.0
            walls.append(
                WallSegment(
                    id=f"W{idx}",
                    start=a,
                    end=b,
                    thickness_mm=250.0 if is_ext else 100.0,
                    is_exterior=is_ext,
                )
            )
            lines.append(ls)
            idx += 1
    return walls, lines


def reconstruct_building_model(
    spec: SemanticBuildingSpec,
    floor_contexts: dict[str, CroppedPlanContext],
    *,
    snap_mode: Literal["none", "neuro_symbolic"] = "neuro_symbolic",
) -> tuple[BuildingModel, dict[str, FloorReconstructionDiagnostics]]:
    """Build a canonical, watertight CyElec BuildingModel from semantic spec + snap contexts."""
    all_rooms: list[Room] = []
    all_walls: list[WallSegment] = []
    all_doors: list[DoorOpening] = []
    all_windows: list[WindowOpening] = []
    sub_boards: list[SubBoardSpec] = []
    db_anchor: DistributionBoardAnchor | None = None
    diagnostics: dict[str, FloorReconstructionDiagnostics] = {}

    x_offset_mm = 0.0
    counters = {"room": 1, "wall": 1, "door": 1, "win": 1, "fix": 1, "furn": 1}

    for f_idx, fspec in enumerate(spec.floors):
        ctx = floor_contexts[fspec.floor]
        mm_x, mm_y, scale_res = calibrate_floor_scale(fspec, ctx)
        raw_polys = [
            snap_polygon_to_axes(rm.poly, ctx.axes_v, ctx.axes_h)
            if snap_mode == "neuro_symbolic"
            else list(rm.poly)
            for rm in fspec.rooms
        ]
        polys_mm = [[(x * mm_x, (1000.0 - y) * mm_y) for x, y in poly] for poly in raw_polys]
        if snap_mode == "neuro_symbolic":
            polys_mm = reconcile_shared_coordinates(polys_mm, tol_mm=190.0)

        f_min_x = min(p[0] for poly in polys_mm for p in poly)
        f_min_y = min(p[1] for poly in polys_mm for p in poly)
        f_max_x = max(p[0] for poly in polys_mm for p in poly)

        def _grid_to_cad(
            gx: float,
            gy: float,
            _mx: float = mm_x,
            _my: float = mm_y,
            _fx: float = f_min_x,
            _fy: float = f_min_y,
            _ox: float = x_offset_mm,
        ) -> Point2D:
            return Point2D(
                x_mm=round(gx * _mx - _fx + _ox, 1),
                y_mm=round((1000.0 - gy) * _my - _fy, 1),
            )

        floor_rooms, room_polys, id_map = _build_floor_rooms(
            fspec, polys_mm, f_min_x, f_min_y, x_offset_mm, counters, snap_mode
        )
        if not floor_rooms:
            continue

        _attach_fixtures_and_furniture(fspec, floor_rooms, id_map, _grid_to_cad, counters)
        f_walls, f_lines = _deduplicate_floor_walls(floor_rooms, room_polys, counters["wall"])
        counters["wall"] += len(f_walls)
        all_walls.extend(f_walls)

        _attach_doors_and_windows(
            fspec,
            floor_rooms,
            id_map,
            f_lines,
            _grid_to_cad,
            all_doors,
            all_windows,
            counters,
            snap_mode,
        )

        db_pt = _resolve_floor_db_anchor(fspec, floor_rooms, _grid_to_cad)
        if f_idx == 0:
            db_anchor = DistributionBoardAnchor(
                id="MDB" if len(spec.floors) > 1 else "DB1", location_mm=db_pt
            )
            if len(spec.floors) > 1:
                sub_boards.append(
                    SubBoardSpec(
                        board_id=f"DB-{fspec.floor}",
                        floor=fspec.floor,
                        parent_board_id="MDB",
                        location_mm=db_pt,
                        submain_length_m=3.0,
                    )
                )
        else:
            sub_boards.append(
                SubBoardSpec(
                    board_id=f"DB-{fspec.floor}",
                    floor=fspec.floor,
                    parent_board_id="MDB",
                    location_mm=db_pt,
                    submain_length_m=8.0 + 4.0 * f_idx,
                )
            )

        align_pct = measure_wall_alignment_pct(
            floor_rooms, f_min_x, f_min_y, x_offset_mm, mm_x, mm_y, ctx
        )
        diagnostics[fspec.floor] = FloorReconstructionDiagnostics(
            floor=fspec.floor,
            rooms=len(floor_rooms),
            area_m2=round(sum(r.area_m2 for r in floor_rooms), 2),
            mm_per_grid_x=round(mm_x, 3),
            mm_per_grid_y=round(mm_y, 3),
            scale_residual_pct=scale_res,
            wall_ink_alignment_pct=align_pct,
            offset_x_mm=x_offset_mm,
            origin_min_x_mm=f_min_x,
            origin_min_y_mm=f_min_y,
        )
        all_rooms.extend(floor_rooms)
        x_offset_mm += (f_max_x - f_min_x) + 4_000.0

    if not all_rooms or db_anchor is None:
        raise ValueError("Agentic reconstruction produced zero valid architectural rooms.")

    total_area = round(sum(r.area_m2 for r in all_rooms), 2)
    model = BuildingModel(
        project_name=spec.project_name[:200],
        building_type=spec.building_type,
        total_floor_area_m2=max(total_area, 1.0),
        rooms=all_rooms,
        walls=all_walls,
        doors=all_doors,
        windows=all_windows,
        db_anchor=db_anchor,
        sub_boards=sub_boards,
    )
    return model, diagnostics


def _build_floor_rooms(
    fspec: SemanticFloorSpec,
    polys_mm: list[list[tuple[float, float]]],
    f_min_x: float,
    f_min_y: float,
    x_offset_mm: float,
    counters: dict[str, int],
    snap_mode: Literal["none", "neuro_symbolic"],
) -> tuple[list[Room], list[Polygon], dict[str, str]]:
    placed_union: Polygon | None = None
    floor_rooms: list[Room] = []
    room_polys: list[Polygon] = []
    id_map: dict[str, str] = {}

    for rm, p_mm in zip(fspec.rooms, polys_mm, strict=True):
        shifted = [(round(x - f_min_x + x_offset_mm, 1), round(y - f_min_y, 1)) for x, y in p_mm]
        poly = make_valid(Polygon(shifted))
        if poly.geom_type == "MultiPolygon":
            poly = max(poly.geoms, key=lambda g: g.area)
        if (
            snap_mode == "neuro_symbolic"
            and placed_union is not None
            and poly.intersects(placed_union)
        ):
            diff = poly.difference(placed_union)
            if diff.geom_type == "MultiPolygon":
                diff = max(diff.geoms, key=lambda g: g.area)
            if diff.geom_type == "Polygon" and diff.area >= 400_000.0:
                poly = diff
        if poly.geom_type != "Polygon" or poly.area < 400_000.0:
            continue
        placed_union = poly if placed_union is None else unary_union([placed_union, poly])
        rid = f"R{counters['room']}"
        counters["room"] += 1
        id_map[rm.id] = rid
        room_polys.append(poly)
        coords = list(poly.exterior.coords)[:-1]
        pts = [Point2D(x_mm=round(x, 1), y_mm=round(y, 1)) for x, y in coords]
        floor_rooms.append(
            Room(
                id=rid,
                raw_label=rm.raw_label,
                normalized_type=rm.room_type,
                floor=fspec.floor,
                polygon_mm=pts,
                area_m2=max(round(poly.area / 1_000_000.0, 2), 0.5),
                is_wet_room=rm.room_type in _WET_ROOM_TYPES,
                is_outdoor=rm.is_outdoor or rm.room_type == RoomType.VERANDA,
                detection_confidence=rm.confidence,
            )
        )
    return floor_rooms, room_polys, id_map


def _attach_fixtures_and_furniture(
    fspec: SemanticFloorSpec,
    floor_rooms: list[Room],
    id_map: dict[str, str],
    grid_to_cad: Callable[[float, float], Point2D],
    counters: dict[str, int],
) -> None:
    room_by_id = {r.id: r for r in floor_rooms}
    for fx in fspec.fixtures:
        rid = id_map.get(fx.room_id)
        if not rid or rid not in room_by_id:
            continue
        p0 = grid_to_cad(fx.box[0], fx.box[3])
        p1 = grid_to_cad(fx.box[2], fx.box[1])
        minx, maxx = min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)
        miny, maxy = min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)
        if maxx - minx < 200.0:
            maxx = minx + 600.0
        if maxy - miny < 200.0:
            maxy = miny + 600.0
        room_by_id[rid].fixtures.append(
            PlumbingFixture(
                id=f"FIX-{counters['fix']}",
                room_id=rid,
                fixture_type=fx.fixture_type,
                polygon_mm=[
                    Point2D(x_mm=minx, y_mm=miny),
                    Point2D(x_mm=maxx, y_mm=miny),
                    Point2D(x_mm=maxx, y_mm=maxy),
                    Point2D(x_mm=minx, y_mm=maxy),
                ],
            )
        )
        counters["fix"] += 1

    for fn in fspec.furniture:
        rid = id_map.get(fn.room_id)
        if not rid or rid not in room_by_id:
            continue
        p0 = grid_to_cad(fn.box[0], fn.box[3])
        p1 = grid_to_cad(fn.box[2], fn.box[1])
        minx, maxx = min(p0.x_mm, p1.x_mm), max(p0.x_mm, p1.x_mm)
        miny, maxy = min(p0.y_mm, p1.y_mm), max(p0.y_mm, p1.y_mm)
        if maxx - minx < 200.0 or maxy - miny < 200.0:
            continue
        room_by_id[rid].furniture.append(
            FurnitureItem(
                id=f"FURN-{counters['furn']}",
                room_id=rid,
                furniture_type=fn.furniture_type,
                polygon_mm=[
                    Point2D(x_mm=minx, y_mm=miny),
                    Point2D(x_mm=maxx, y_mm=miny),
                    Point2D(x_mm=maxx, y_mm=maxy),
                    Point2D(x_mm=minx, y_mm=maxy),
                ],
                centroid_mm=Point2D(x_mm=(minx + maxx) * 0.5, y_mm=(miny + maxy) * 0.5),
            )
        )
        counters["furn"] += 1


def _attach_doors_and_windows(
    fspec: SemanticFloorSpec,
    floor_rooms: list[Room],
    id_map: dict[str, str],
    floor_wall_lines: list[LineString],
    grid_to_cad: Callable[[float, float], Point2D],
    all_doors: list[DoorOpening],
    all_windows: list[WindowOpening],
    counters: dict[str, int],
    snap_mode: Literal["none", "neuro_symbolic"],
) -> None:
    for d in fspec.doors:
        rid = id_map.get(d.room_id, floor_rooms[0].id)
        pt = grid_to_cad(d.x, d.y)
        if snap_mode == "neuro_symbolic" and floor_wall_lines:
            sp = Point(pt.x_mm, pt.y_mm)
            best_ls = min(floor_wall_lines, key=lambda ln: ln.distance(sp))
            if best_ls.distance(sp) < 600.0:
                proj = best_ls.interpolate(best_ls.project(sp))
                pt = Point2D(x_mm=round(proj.x, 1), y_mm=round(proj.y, 1))
        all_doors.append(
            DoorOpening(
                id=f"D{counters['door']}",
                room_id=rid,
                hinge=pt,
                width_mm=d.width_mm,
                angle_deg=d.angle_deg,
                swing_dir=d.swing_dir,
            )
        )
        counters["door"] += 1

    for win in fspec.windows:
        rid = id_map.get(win.room_id, floor_rooms[0].id)
        p1 = grid_to_cad(win.x1, win.y1)
        p2 = grid_to_cad(win.x2, win.y2)
        if snap_mode == "neuro_symbolic" and floor_wall_lines:
            mid = Point((p1.x_mm + p2.x_mm) * 0.5, (p1.y_mm + p2.y_mm) * 0.5)
            best_ls = min(floor_wall_lines, key=lambda ln: ln.distance(mid))
            if best_ls.distance(mid) < 600.0:
                q1 = best_ls.interpolate(best_ls.project(Point(p1.x_mm, p1.y_mm)))
                q2 = best_ls.interpolate(best_ls.project(Point(p2.x_mm, p2.y_mm)))
                if q1.distance(q2) >= 350.0:
                    p1 = Point2D(x_mm=round(q1.x, 1), y_mm=round(q1.y, 1))
                    p2 = Point2D(x_mm=round(q2.x, 1), y_mm=round(q2.y, 1))
        all_windows.append(WindowOpening(id=f"WIN{counters['win']}", room_id=rid, start=p1, end=p2))
        counters["win"] += 1


def _resolve_floor_db_anchor(
    fspec: SemanticFloorSpec,
    floor_rooms: list[Room],
    grid_to_cad: Callable[[float, float], Point2D],
) -> Point2D:
    if fspec.db_hint is not None:
        return grid_to_cad(fspec.db_hint[0], fspec.db_hint[1])
    dry = [r for r in floor_rooms if not r.is_wet_room and not r.is_outdoor]
    pref = [
        r
        for r in dry
        if r.normalized_type in (RoomType.CORRIDOR, RoomType.COMMON_LOBBY, RoomType.UTILITY)
    ]
    chosen = pref[0] if pref else (dry[0] if dry else floor_rooms[0])
    return chosen.centroid_mm()


def export_clean_recreated_dxf_text(model: BuildingModel) -> str:
    """Serialize a clean AutoCAD R2018 architectural DXF directly from the reconstructed model."""
    doc = render_building_to_dxf(model)
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue()
