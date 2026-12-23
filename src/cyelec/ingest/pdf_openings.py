"""Vector PDF architectural door-swing & exterior-window opening extractor.

Recovers `DoorOpening` and `WindowOpening` models directly from CAD-exported PDF vector
segments and room polygons so light switches snap cleanly to doorway latch sides and sockets
respect door swings & exterior glazing per BS 7671 / Neufert conventions.
"""

from __future__ import annotations

import math

from shapely.geometry import LineString, Point, Polygon
from shapely.prepared import prep

from cyelec.models.building import DoorOpening, Point2D, Room, WindowOpening


def _seg_len(a: Point2D, b: Point2D) -> float:
    return math.hypot(b.x_mm - a.x_mm, b.y_mm - a.y_mm)


def _edge_angle_deg(a: Point2D, b: Point2D) -> float:
    return round(math.degrees(math.atan2(b.y_mm - a.y_mm, b.x_mm - a.x_mm)) % 360.0, 1)


def _is_nearly_parallel(ang1: float, ang2: float, tol_deg: float = 12.0) -> bool:
    diff = abs((ang1 - ang2) % 180.0)
    return min(diff, 180.0 - diff) <= tol_deg


def _is_door_leaf_angle(ang1: float, ang2: float) -> tuple[bool, bool]:
    """Return (is_valid_door_angle, is_oblique_leaf) for 90° and 30°-65° Cyprus door leaves."""
    diff = abs((ang1 - ang2) % 180.0)
    ang = min(diff, 180.0 - diff)
    if 72.0 <= ang <= 90.0:
        return True, False
    if 32.0 <= ang < 72.0:
        return True, True
    return False, False


def extract_pdf_doors_and_windows(
    rooms: list[Room],
    all_segs_mm: list[tuple[Point2D, Point2D, float]],
    *,
    heavy_wall_lw: float = 0.35,
) -> tuple[list[DoorOpening], list[WindowOpening]]:
    """Extract architectural DoorOpening & WindowOpening records from vector PDF linework."""
    if not rooms or not all_segs_mm:
        return [], []

    room_polys: list[tuple[Room, Polygon]] = []
    for r in rooms:
        p = Polygon([(pt.x_mm, pt.y_mm) for pt in r.polygon_mm])
        if not p.is_valid:
            fixed = p.buffer(0.0)
            if isinstance(fixed, Polygon) and fixed.area > 0.0:
                p = fixed
        if p.area > 0.0:
            room_polys.append((r, p))

    if not room_polys:
        return [], []

    # Pre-filter thin architectural segments (doors, swing leaves, window glazing lines)
    thin_segs: list[tuple[Point2D, Point2D, float, float]] = []
    arc_chords: list[tuple[float, float]] = []
    max_door_lw = max(heavy_wall_lw * 1.15, 0.72)
    for p0, p1, lw in all_segs_mm[:14000]:
        if lw <= 0.0 or lw > max_door_lw:
            continue
        length = _seg_len(p0, p1)
        if 520.0 <= length <= 3600.0:
            thin_segs.append((p0, p1, length, _edge_angle_deg(p0, p1)))
        elif 45.0 <= length < 520.0 and lw <= 0.45:
            # Swing arc chords (Bezier tessellations) near door leaf tips validate oblique leaves
            arc_chords.append(((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5))

    doors: list[DoorOpening] = []
    windows: list[WindowOpening] = []
    seen_door_pts: list[tuple[float, float]] = []
    seen_win_pts: list[tuple[float, float]] = []

    def _near_existing(x: float, y: float, pts: list[tuple[float, float]], tol: float) -> bool:
        return any(math.hypot(x - ex, y - ey) <= tol for ex, ey in pts)

    def _has_swing_arc_near(tip: Point2D, hinge: Point2D, radius: float) -> bool:
        ring_hits = 0
        near_tip = False
        for ax, ay in arc_chords:
            d_tip = math.hypot(ax - tip.x_mm, ay - tip.y_mm)
            if d_tip <= radius * 1.18:
                d_h = math.hypot(ax - hinge.x_mm, ay - hinge.y_mm)
                if 0.62 * radius <= d_h <= 1.22 * radius:
                    ring_hits += 1
                    if d_tip <= radius * 0.55:
                        near_tip = True
                    if ring_hits >= 2 and near_tip:
                        return True
        return False

    # 1. Door leaf detection: a thin segment (620..1220 mm, or 520..1100 mm paired double-leaf)
    #    with one endpoint anchored on a room boundary wall (<= 270 mm for 250 mm Cyprus masonry)
    #    and oriented 72-90° OR 32-72° with a confirming swing arc. Outward-swinging WC/entry
    #    doors are accepted when a confirming swing arc validates the leaf outside the room.
    for r_idx, (r, rpoly) in enumerate(room_polys):
        bx0, by0, bx1, by1 = rpoly.bounds
        pad = 380.0
        r_pts = r.polygon_mm
        n_edges = len(r_pts)
        edges: list[tuple[LineString, float]] = []
        for i in range(n_edges):
            ea, eb = r_pts[i], r_pts[(i + 1) % n_edges]
            if _seg_len(ea, eb) >= 350.0:
                edges.append(
                    (LineString([(ea.x_mm, ea.y_mm), (eb.x_mm, eb.y_mm)]), _edge_angle_deg(ea, eb))
                )

        room_door_count = 0
        rpoly_buf_prep = prep(rpoly.buffer(160.0))
        double_leaf_cands: list[tuple[Point2D, Point2D, float, float, int]] = []
        for p0, p1, seg_l, seg_ang in thin_segs:
            if room_door_count >= 5:
                break
            if not (520.0 <= seg_l <= 1220.0):
                continue
            if (
                max(p0.x_mm, p1.x_mm) < bx0 - pad
                or min(p0.x_mm, p1.x_mm) > bx1 + pad
                or max(p0.y_mm, p1.y_mm) < by0 - pad
                or min(p0.y_mm, p1.y_mm) > by1 + pad
            ):
                continue

            pt0 = Point(p0.x_mm, p0.y_mm)
            pt1 = Point(p1.x_mm, p1.y_mm)
            d0 = float(rpoly.exterior.distance(pt0))
            d1 = float(rpoly.exterior.distance(pt1))
            if min(d0, d1) > 270.0 or max(d0, d1) < 380.0:
                continue

            hinge_pt = p0 if d0 <= d1 else p1
            tip_pt = p1 if d0 <= d1 else p0
            in_room = rpoly_buf_prep.contains(Point(tip_pt.x_mm, tip_pt.y_mm))
            has_arc: bool | None = None
            if not in_room:
                has_arc = _has_swing_arc_near(tip_pt, hinge_pt, seg_l)
                if not has_arc:
                    continue

            # Find closest wall edge at the hinge point and check perpendicular or oblique leaf
            h_shapely = Point(hinge_pt.x_mm, hinge_pt.y_mm)
            best_edge: tuple[LineString, float] | None = None
            best_eidx = -1
            best_ed = 285.0
            for e_i, (eline, eang) in enumerate(edges):
                ed = float(eline.distance(h_shapely))
                if ed < best_ed:
                    best_ed = ed
                    best_edge = (eline, eang)
                    best_eidx = e_i
            if best_edge is None:
                continue
            valid_ang, is_oblique = _is_door_leaf_angle(seg_ang, best_edge[1])
            if not valid_ang:
                continue
            if is_oblique:
                if has_arc is None:
                    has_arc = _has_swing_arc_near(tip_pt, hinge_pt, seg_l)
                if not has_arc:
                    continue

            if seg_l < 620.0:
                double_leaf_cands.append((hinge_pt, tip_pt, seg_l, best_edge[1], best_eidx))
                continue

            if _near_existing(hinge_pt.x_mm, hinge_pt.y_mm, seen_door_pts, 550.0):
                continue

            seen_door_pts.append((hinge_pt.x_mm, hinge_pt.y_mm))
            room_door_count += 1
            doors.append(
                DoorOpening(
                    id=f"PDF-D{len(doors) + 1}",
                    room_id=r.id,
                    hinge=hinge_pt,
                    width_mm=round(seg_l, 1),
                    angle_deg=best_edge[1],
                    swing_dir="ccw",
                )
            )

        # Pair narrow symmetric double-leaf doors (520..620 mm each, hinges 1000..2200 mm apart)
        used_dl: set[int] = set()
        for i in range(len(double_leaf_cands)):
            if room_door_count >= 5 or i in used_dl:
                continue
            h1, _t1, l1, ang1, e1 = double_leaf_cands[i]
            for j in range(i + 1, len(double_leaf_cands)):
                if j in used_dl:
                    continue
                h2, _t2, l2, _ang2, e2 = double_leaf_cands[j]
                if e1 != e2 or abs(l1 - l2) > 120.0:
                    continue
                span = _seg_len(h1, h2)
                if 1000.0 <= span <= 2200.0 and not _near_existing(
                    h1.x_mm, h1.y_mm, seen_door_pts, 550.0
                ):
                    used_dl.add(i)
                    used_dl.add(j)
                    seen_door_pts.append((h1.x_mm, h1.y_mm))
                    seen_door_pts.append((h2.x_mm, h2.y_mm))
                    room_door_count += 1
                    doors.append(
                        DoorOpening(
                            id=f"PDF-D{len(doors) + 1}",
                            room_id=r.id,
                            hinge=h1,
                            width_mm=round(span, 1),
                            angle_deg=ang1,
                            swing_dir="ccw",
                        )
                    )
                    break

        # 2. Exterior glazing / window & interior/veranda sliding-door detection:
        #    2+ parallel closely-spaced thin segments aligned with a room boundary wall edge.
        win_cands: list[tuple[Point2D, Point2D, float, float]] = []
        for p0, p1, seg_l, seg_ang in thin_segs:
            if not (650.0 <= seg_l <= 3600.0):
                continue
            if (
                max(p0.x_mm, p1.x_mm) < bx0 - 240.0
                or min(p0.x_mm, p1.x_mm) > bx1 + 240.0
                or max(p0.y_mm, p1.y_mm) < by0 - 240.0
                or min(p0.y_mm, p1.y_mm) > by1 + 240.0
            ):
                continue
            mid = Point((p0.x_mm + p1.x_mm) * 0.5, (p0.y_mm + p1.y_mm) * 0.5)
            if float(rpoly.exterior.distance(mid)) <= 220.0:
                win_cands.append((p0, p1, seg_l, seg_ang))

        room_win_count = 0
        for i in range(len(win_cands)):
            if room_win_count >= 4:
                break
            a0, a1, la, aa = win_cands[i]
            amx, amy = (a0.x_mm + a1.x_mm) * 0.5, (a0.y_mm + a1.y_mm) * 0.5
            if _near_existing(amx, amy, seen_win_pts, 750.0):
                continue
            # Check for a paired parallel glazing/panel line
            pair_sep: float | None = None
            for j in range(i + 1, len(win_cands)):
                b0, b1, lb, ab = win_cands[j]
                if abs(la - lb) > max(220.0, 0.25 * la):
                    continue
                if not _is_nearly_parallel(aa, ab, tol_deg=8.0):
                    continue
                bmx, bmy = (b0.x_mm + b1.x_mm) * 0.5, (b0.y_mm + b1.y_mm) * 0.5
                sep = math.hypot(amx - bmx, amy - bmy)
                if 10.0 <= sep <= 190.0:
                    pair_sep = sep
                    break
            if pair_sep is None:
                continue
            # Ensure parallel to a boundary wall edge (not interior furniture/stair treads!)
            am_pt = Point(amx, amy)
            aligned_edge = any(
                float(el.distance(am_pt)) <= 200.0 and _is_nearly_parallel(aa, eang, tol_deg=10.0)
                for el, eang in edges
            )
            if not aligned_edge:
                continue

            # Sliding/pocket door: 1200..3600 mm parallel pair (10..120 mm apart) shared between
            # two adjacent room polygons (interior partition or indoor-to-veranda slider).
            is_shared_wall = any(
                other_idx != r_idx and float(other_poly.exterior.distance(am_pt)) <= 260.0
                for other_idx, (_other_r, other_poly) in enumerate(room_polys)
            )
            if (
                is_shared_wall
                and 1200.0 <= la <= 3600.0
                and 10.0 <= pair_sep <= 120.0
                and room_door_count < 5
                and not _near_existing(a0.x_mm, a0.y_mm, seen_door_pts, 750.0)
                and not _near_existing(amx, amy, seen_door_pts, 750.0)
            ):
                seen_door_pts.append((a0.x_mm, a0.y_mm))
                seen_win_pts.append((amx, amy))
                room_door_count += 1
                doors.append(
                    DoorOpening(
                        id=f"PDF-D{len(doors) + 1}",
                        room_id=r.id,
                        hinge=a0,
                        width_mm=round(min(la, 2400.0), 1),
                        angle_deg=aa,
                        swing_dir="ccw",
                    )
                )
                continue

            if la > 3000.0 or pair_sep < 15.0:
                continue
            seen_win_pts.append((amx, amy))
            room_win_count += 1
            windows.append(
                WindowOpening(
                    id=f"PDF-W{len(windows) + 1}",
                    room_id=r.id,
                    start=a0,
                    end=a1,
                )
            )

    return doors, windows
