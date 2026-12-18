"""DXF wet zones, conduit curves, ELV interlinks and decollided device block placement."""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from contextlib import suppress

from ezdxf.document import Drawing
from ezdxf.layouts.layout import Modelspace

from cyelec.models.electrical import CadLayerConfig, CircuitCategory
from cyelec.models.spatial import DeviceType, Phase2DesignResult, PlacedDevice, SpatialLayoutResult
from cyelec.render.dxf_layout.blocks import _conduit_layer_for_category
from cyelec.render.dxf_layout.underlay import (
    _BLOCK_NAMES,
    _ELV_DEVICE_TYPES,
    _LIGHTING_DEVICE_TYPES,
    _POWER_DEVICE_TYPES,
    LayoutDiscipline,
)
from cyelec.render.layers import resolve_dxf_layer_for_device

Box = tuple[float, float, float, float]


def _boxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    pad: float = 0.0,
) -> bool:
    return not (
        a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1]
    )


class OccupiedBoxIndex(list[Box]):
    """List of occupied label boxes backed by a uniform 2D spatial hash grid.

    Behaves exactly like ``list`` for callers that only ``append``/iterate, while
    :meth:`collides` answers "does any stored box overlap?" by probing only the grid
    cells touched by the query box. ``any()`` is order independent, so results are
    identical to the historical linear scan.
    """

    _MAX_CELLS_PER_BOX = 64

    def __init__(self, cell_size: float, boxes: list[Box] | None = None) -> None:
        super().__init__()
        self._cell = cell_size if cell_size > 0 else 1.0
        self._grid: dict[tuple[int, int], list[Box]] = defaultdict(list)
        self._large: list[Box] = []
        for b in boxes or ():
            self.append(b)

    def _span(self, x0: float, y0: float, x1: float, y1: float) -> tuple[int, int, int, int]:
        c = self._cell
        return (
            math.floor(x0 / c),
            math.floor(y0 / c),
            math.floor(x1 / c),
            math.floor(y1 / c),
        )

    def append(self, box: Box) -> None:
        super().append(box)
        i0, j0, i1, j1 = self._span(*box)
        if (i1 - i0 + 1) * (j1 - j0 + 1) > self._MAX_CELLS_PER_BOX:
            self._large.append(box)
            return
        grid = self._grid
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                grid[(i, j)].append(box)

    def collides(self, box: Box, pad: float) -> bool:
        """Return True when ``box`` overlaps any stored box using ``_boxes_overlap`` semantics."""
        for ob in self._large:
            if _boxes_overlap(box, ob, pad=pad):
                return True
        i0, j0, i1, j1 = self._span(box[0] - pad, box[1] - pad, box[2] + pad, box[3] + pad)
        grid = self._grid
        for i in range(i0, i1 + 1):
            for j in range(j0, j1 + 1):
                cell = grid.get((i, j))
                if cell is None:
                    continue
                for ob in cell:
                    if _boxes_overlap(box, ob, pad=pad):
                        return True
        return False


def _any_collision(occupied_boxes: list[Box], box: Box, pad: float) -> bool:
    if isinstance(occupied_boxes, OccupiedBoxIndex):
        return occupied_boxes.collides(box, pad)
    return any(_boxes_overlap(box, ob, pad=pad) for ob in occupied_boxes)


def _place_decollided_label(
    x: float,
    y: float,
    text: str,
    text_h: float,
    occupied_boxes: list[tuple[float, float, float, float]],
    inv_scale: float,
) -> tuple[float, float]:
    """Select the first collision-free label insertion point around (x, y) deterministically."""
    w = max(text_h * 0.65 * len(text), text_h * 2.5)
    h = text_h * 1.25
    r1 = 155.0 * inv_scale
    r2 = 310.0 * inv_scale
    r3 = 470.0 * inv_scale
    pad = 25.0 * inv_scale

    candidates: list[tuple[float, float]] = []
    for rad in (r1, r2, r3):
        candidates.extend(
            [
                (x + rad, y + rad * 0.35),  # E-NE
                (x + rad, y - rad * 0.35 - h),  # E-SE
                (x - rad - w, y + rad * 0.35),  # W-NW
                (x - rad - w, y - rad * 0.35 - h),  # W-SW
                (x - w * 0.5, y + rad),  # N
                (x - w * 0.5, y - rad - h),  # S
                (x + rad * 0.7, y + rad * 0.85),  # NE
                (x - rad * 0.7 - w, y - rad * 0.85 - h),  # SW
            ]
        )

    for cx, cy in candidates:
        cand_box = (cx, cy, cx + w, cy + h)
        if not _any_collision(occupied_boxes, cand_box, pad):
            occupied_boxes.append(cand_box)
            return cx, cy

    # Deterministic non-overlapping vertical stack fallback in extreme density corners
    fx, fy = candidates[0]
    while _any_collision(occupied_boxes, (fx, fy, fx + w, fy + h), pad):
        fy += h + pad * 2.0
    occupied_boxes.append((fx, fy, fx + w, fy + h))
    return fx, fy


def _add_dashed_curve(
    msp: Modelspace,
    p0: tuple[float, float],
    p1: tuple[float, float],
    *,
    layer: str,
    bulge_frac: float = 0.16,
    dash_count: int = 9,
) -> None:
    """Draw a clean quadratic Bezier dashed switch-leg control arc in Model Space."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    dist = math.hypot(dx, dy)
    if dist < 1e-6:
        return
    # Control point offset perpendicular to chord
    nx, ny = -dy / dist, dx / dist
    cx = (x0 + x1) * 0.5 + nx * (dist * bulge_frac)
    cy = (y0 + y1) * 0.5 + ny * (dist * bulge_frac)
    steps = max(6, dash_count * 2)
    pts: list[tuple[float, float]] = []
    for k in range(steps + 1):
        t = k / float(steps)
        mt = 1.0 - t
        px = mt * mt * x0 + 2.0 * mt * t * cx + t * t * x1
        py = mt * mt * y0 + 2.0 * mt * t * cy + t * t * y1
        pts.append((px, py))
    add_line = msp.add_line
    for k in range(0, len(pts) - 1, 2):
        add_line(pts[k], pts[k + 1], dxfattribs={"layer": layer})


def _add_dxf_wet_zones(
    msp: Modelspace,
    spatial: SpatialLayoutResult,
    inv_scale: float,
    discipline: LayoutDiscipline,
) -> None:
    """Add BS 7671 Section 701 wet-zone boundary polylines to modelspace."""

    def _s(v_mm: float) -> float:
        return round(v_mm * inv_scale, 4)

    # 1. Section 701 wet-zone polygons (Power & Combined sheets)
    if discipline in ("combined", "power"):
        for wz in spatial.wet_zones:
            for ring in wz.zone_0_polygons_mm:
                msp.add_lwpolyline(
                    [(_s(p.x_mm), _s(p.y_mm)) for p in ring],
                    close=True,
                    dxfattribs={"layer": "E-WETZONE-Z0"},
                )
            for ring in wz.zone_2_polygons_mm:
                msp.add_lwpolyline(
                    [(_s(p.x_mm), _s(p.y_mm)) for p in ring],
                    close=True,
                    dxfattribs={"layer": "E-WETZONE-Z2"},
                )
            for ring in wz.socket_exclusion_polygons_mm:
                msp.add_lwpolyline(
                    [(_s(p.x_mm), _s(p.y_mm)) for p in ring],
                    close=True,
                    dxfattribs={"layer": "E-WETZONE-EXCL"},
                )


def _add_dxf_conduit_routes(
    doc: Drawing,
    msp: Modelspace,
    result: Phase2DesignResult,
    inv_scale: float,
    discipline: LayoutDiscipline,
) -> tuple[dict[str, str], list[tuple[float, float, str, str]]]:
    """Add home-run arrows, loop arcs & NetworkX conduit routes; return floor map & anchors."""
    spatial = result.spatial
    db_anchor = result.design.building.db_anchor

    def _s(v_mm: float) -> float:
        return round(v_mm * inv_scale, 4)

    # 2. Cyprus Home-Run Arrows + Loop Arcs (full NetworkX routes kept on E-ROUTE-CONDUIT)
    circuit_map = {c.spec.circuit_id: c for c in result.design.circuits}
    circuit_cat_map = {c.spec.circuit_id: c.spec.category for c in result.design.circuits}
    room_floor: dict[str, str] = {r.id: r.floor for r in result.design.building.rooms}
    drafting_style = result.design.residential_brief.conduit_drafting_style
    use_homerun_style = drafting_style in ("cyprus_clean", "homerun_arcs")

    if use_homerun_style and "E-ROUTE-CONDUIT" in doc.layers:
        with suppress(Exception):
            doc.layers.get("E-ROUTE-CONDUIT").off()

    def _route_included(cid: str) -> bool:
        if discipline == "elv":
            return False
        cat = circuit_cat_map.get(cid)
        is_lite = cat in (CircuitCategory.LIGHTING, CircuitCategory.EMERGENCY_LIGHTING)
        if discipline == "lighting":
            return is_lite
        if discipline == "power":
            return not is_lite
        return True

    active_routes = [rc for rc in spatial.routed_circuits if _route_included(rc.circuit_id)]
    devs_by_id_all = {d.device_id: d for d in spatial.devices}
    from cyelec.render.i18n import board_display_code
    from cyelec.solver.cyprus_tags import build_circuit_tag_map

    short_tag_map = build_circuit_tag_map(
        result.design.circuits, result.design.circuit_tag_style, short=True
    )
    board_locs: dict[str, tuple[float, float]] = {
        db_anchor.id: (db_anchor.location_mm.x_mm, db_anchor.location_mm.y_mm)
    }
    board_id_by_floor: dict[str, str] = {}
    for sb in result.design.building.sub_boards:
        board_locs[sb.board_id] = (sb.location_mm.x_mm, sb.location_mm.y_mm)
        board_id_by_floor[sb.floor] = sb.board_id

    # Index coincident corridor segments so parallel runs fan out perpendicularly (35 mm pitch)
    seg_circuits: dict[tuple[tuple[int, int], tuple[int, int]], list[str]] = defaultdict(list)
    for rc in active_routes:
        for seg in rc.segments:
            p1 = (round(seg.start_mm.x_mm / 50.0), round(seg.start_mm.y_mm / 50.0))
            p2 = (round(seg.end_mm.x_mm / 50.0), round(seg.end_mm.y_mm / 50.0))
            key = (p1, p2) if p1 <= p2 else (p2, p1)
            if rc.circuit_id not in seg_circuits[key]:
                seg_circuits[key].append(rc.circuit_id)

    pitch_mm = 35.0
    max_fan_mm = 210.0
    trunk_callout_anchors: list[tuple[float, float, str, str]] = []
    for rc in active_routes:
        cond_layer = _conduit_layer_for_category(circuit_cat_map.get(rc.circuit_id))
        route_layer = "E-ROUTE-CONDUIT" if use_homerun_style else cond_layer
        solved_c = circuit_map.get(rc.circuit_id)
        for seg_idx, seg in enumerate(rc.segments):
            x1, y1 = seg.start_mm.x_mm, seg.start_mm.y_mm
            x2, y2 = seg.end_mm.x_mm, seg.end_mm.y_mm
            p1 = (round(x1 / 50.0), round(y1 / 50.0))
            p2 = (round(x2 / 50.0), round(y2 / 50.0))
            key = (p1, p2) if p1 <= p2 else (p2, p1)
            occupants = seg_circuits[key]
            n_occ = len(occupants)
            ox_mm, oy_mm = 0.0, 0.0
            if n_occ > 1:
                slot = occupants.index(rc.circuit_id)
                eff_pitch = min(pitch_mm, (2.0 * max_fan_mm) / max(1, n_occ - 1))
                offset = (slot - (n_occ - 1) / 2.0) * eff_pitch
                ax, ay, bx, by = (x1, y1, x2, y2) if p1 <= p2 else (x2, y2, x1, y1)
                seg_len = math.hypot(bx - ax, by - ay)
                if seg_len > 1e-3:
                    nx, ny = -(by - ay) / seg_len, (bx - ax) / seg_len
                    ox_mm, oy_mm = nx * offset, ny * offset

            sx1, sy1 = _s(x1 + ox_mm), _s(y1 + oy_mm)
            sx2, sy2 = _s(x2 + ox_mm), _s(y2 + oy_mm)
            msp.add_line((sx1, sy1), (sx2, sy2), dxfattribs={"layer": route_layer})

            # In full_routed mode, draw departure arrow right at DB
            if (not use_homerun_style) and seg_idx == 0:
                seg_l = math.hypot(sx2 - sx1, sy2 - sy1)
                if seg_l > _s(250.0):
                    ux, uy = (sx2 - sx1) / seg_l, (sy2 - sy1) / seg_l
                    hx = sx1 + ux * _s(220.0)
                    hy = sy1 + uy * _s(220.0)
                    tick = _s(55.0)
                    msp.add_line(
                        (hx, hy),
                        (hx - ux * tick - uy * tick, hy - uy * tick + ux * tick),
                        dxfattribs={"layer": cond_layer},
                    )
                    msp.add_line(
                        (hx, hy),
                        (hx - ux * tick + uy * tick, hy - uy * tick - ux * tick),
                        dxfattribs={"layer": cond_layer},
                    )
                    if solved_c is not None and discipline != "combined":
                        cores = 5 if solved_c.spec.is_three_phase else 3
                        conduit_d = "25mm" if solved_c.cable_mm2 >= 4.0 else "20mm"
                        disp_cid = short_tag_map.get(rc.circuit_id, rc.circuit_id)
                        callout = f"{disp_cid}:{conduit_d} {cores}x{solved_c.cable_mm2:g}"
                        trunk_callout_anchors.append((hx, hy, callout, cond_layer))

        # Cyprus Consultant Home-Run Drafting: strict per-floor daisy-chain arcs + Home-Run Arrow
        if use_homerun_style:
            c_devs = [devs_by_id_all[did] for did in rc.device_ids if did in devs_by_id_all]
            if discipline == "lighting":
                c_devs = [d for d in c_devs if d.device_type in _LIGHTING_DEVICE_TYPES]
            elif discipline == "power":
                c_devs = [d for d in c_devs if d.device_type in _POWER_DEVICE_TYPES]
            if c_devs:
                devs_by_flr_room: dict[tuple[str, str], list[PlacedDevice]] = defaultdict(list)
                for cd in c_devs:
                    devs_by_flr_room[(room_floor.get(cd.room_id, "GF"), cd.room_id)].append(cd)
                for (flr, _rid), f_devs in devs_by_flr_room.items():
                    true_bid = solved_c.spec.board_id if solved_c else db_anchor.id
                    local_bid = (
                        true_bid
                        if true_bid in board_locs
                        else (board_id_by_floor.get(flr) or true_bid)
                    )
                    db_xy = board_locs.get(
                        local_bid,
                        (db_anchor.location_mm.x_mm, db_anchor.location_mm.y_mm),
                    )
                    ordered = sorted(
                        f_devs,
                        key=lambda d: math.hypot(
                            d.location_mm.x_mm - db_xy[0], d.location_mm.y_mm - db_xy[1]
                        ),
                    )
                    if cond_layer != "E-COND-LITE" and len(ordered) >= 2:
                        for a_dev, b_dev in itertools.pairwise(ordered):
                            dist_mm = math.hypot(
                                b_dev.location_mm.x_mm - a_dev.location_mm.x_mm,
                                b_dev.location_mm.y_mm - a_dev.location_mm.y_mm,
                            )
                            if 100.0 <= dist_mm <= 6500.0:
                                _add_dashed_curve(
                                    msp,
                                    (_s(a_dev.location_mm.x_mm), _s(a_dev.location_mm.y_mm)),
                                    (_s(b_dev.location_mm.x_mm), _s(b_dev.location_mm.y_mm)),
                                    layer=cond_layer,
                                    bulge_frac=0.14,
                                    dash_count=7,
                                )
                    first_d = ordered[0]
                    fx, fy = _s(first_d.location_mm.x_mm), _s(first_d.location_mm.y_mm)
                    dx_db = _s(db_xy[0]) - fx
                    dy_db = _s(db_xy[1]) - fy
                    d_len = math.hypot(dx_db, dy_db)
                    ux, uy = (dx_db / d_len, dy_db / d_len) if d_len > 1e-3 else (1.0, 0.0)
                    stub = _s(520.0)
                    hx, hy = fx + ux * stub, fy + uy * stub
                    msp.add_line((fx, fy), (hx, hy), dxfattribs={"layer": cond_layer})
                    tick = _s(90.0)
                    msp.add_line(
                        (hx, hy),
                        (hx - ux * tick - uy * tick * 0.6, hy - uy * tick + ux * tick * 0.6),
                        dxfattribs={"layer": cond_layer},
                    )
                    msp.add_line(
                        (hx, hy),
                        (hx - ux * tick + uy * tick * 0.6, hy - uy * tick - ux * tick * 0.6),
                        dxfattribs={"layer": cond_layer},
                    )
                    if solved_c is not None and discipline != "combined":
                        cores = 5 if solved_c.spec.is_three_phase else 3
                        conduit_d = "25mm" if solved_c.cable_mm2 >= 4.0 else "20mm"
                        true_bid_disp = board_display_code(result.design, true_bid)
                        disp_cid = short_tag_map.get(rc.circuit_id, rc.circuit_id)
                        callout = (
                            f"->{true_bid_disp} {disp_cid}:{conduit_d} "
                            f"{cores}x{solved_c.cable_mm2:g}"
                        )
                        trunk_callout_anchors.append((hx, hy, callout, cond_layer))
            elif rc.segments:
                s0 = rc.segments[0]
                sx1, sy1 = _s(s0.start_mm.x_mm), _s(s0.start_mm.y_mm)
                sx2, sy2 = _s(s0.end_mm.x_mm), _s(s0.end_mm.y_mm)
                msp.add_line((sx1, sy1), (sx2, sy2), dxfattribs={"layer": cond_layer})

    # Add inter-floor stairwell strapper callouts in Model Space on lighting / combined sheets
    if discipline in ("combined", "lighting"):
        from cyelec.floors import compute_stairwell_floor_links
        from cyelec.models.building import RoomType

        stair_links = compute_stairwell_floor_links(result.design.building)
        if stair_links:
            stair_cid_by_room: dict[str, str] = {}
            for c in result.design.circuits:
                if c.spec.category == CircuitCategory.LIGHTING:
                    for rid in c.spec.room_ids:
                        stair_cid_by_room[rid] = c.spec.circuit_id
            for room in result.design.building.rooms:
                if room.normalized_type != RoomType.STAIRWELL or room.floor not in stair_links:
                    continue
                link = stair_links[room.floor]
                cid_s = stair_cid_by_room.get(room.id, "")
                sfx = f" ({cid_s})" if cid_s else ""
                if link.role == "bottom" and link.next_floor:
                    txt = f"UP STRAP->{link.next_floor}{sfx}"
                elif link.role == "top" and link.prev_floor:
                    txt = f"DN STRAP<-{link.prev_floor}{sfx}"
                else:
                    txt = f"UP/DN STRAP {link.prev_floor}/{link.next_floor}{sfx}"
                c_pt = room.centroid_mm()
                trunk_callout_anchors.append((_s(c_pt.x_mm), _s(c_pt.y_mm), txt, "E-COND-LITE"))

    return room_floor, trunk_callout_anchors


_DXF_STATIC_DEVICE_TAGS: dict[DeviceType, str] = {
    DeviceType.EAC_METER_CABINET: "EAC-MC H+1500",
    DeviceType.EARTH_PIT: "EP EARTH PIT",
    DeviceType.KITCHEN_FCU: "SFCU 13A H+1150",
    DeviceType.VRV_INDOOR_ISOLATOR: "FCU",
    DeviceType.TELECOM_CABINET: "9U-RACK/ONT H+1800",
    DeviceType.INTERCOM_OUTDOOR: "V-INTERCOM-EXT",
    DeviceType.ALARM_PANEL: "ALARM-PANEL",
    DeviceType.ALARM_KEYPAD: "KP H+1400",
    DeviceType.ALARM_SIREN: "SIREN H+3000",
}

_DXF_SHORT_ID_TAG_TEMPLATES: dict[DeviceType, str] = {
    DeviceType.DATA_RJ45: "2xCAT6:{sid}",
    DeviceType.TV_OUTLET: "TV/SAT:{sid}",
    DeviceType.WIFI_AP: "WIFI-AP:{sid}",
    DeviceType.INTERCOM_INDOOR: "V-MON:{sid} H+1500",
    DeviceType.ALARM_PIR: "PIR:{sid}",
    DeviceType.CCTV_CAMERA: "CCTV:{sid} IP67",
    DeviceType.KNX_KEYPAD: "KNX:{sid} H+1200",
    DeviceType.ROOM_THERMOSTAT: "TH:{sid} H+1500",
}

_DXF_LAYER_GROUPS: tuple[tuple[frozenset[DeviceType], str, bool], ...] = (
    (
        frozenset(
            {
                DeviceType.LUMINAIRE,
                DeviceType.PENDANT_LIGHT,
                DeviceType.WALL_SCONCE,
                DeviceType.LINEAR_COVE,
                DeviceType.OUTDOOR_PIR_LIGHT,
                DeviceType.EXTERIOR_FACADE_LIGHT,
                DeviceType.GARDEN_BOLLARD,
                DeviceType.MIRROR_LIGHT,
                DeviceType.EXHAUST_FAN,
                DeviceType.EMERGENCY_LUMINAIRE,
                DeviceType.EXIT_SIGN,
            }
        ),
        "E-LITE",
        False,
    ),
    (
        frozenset(
            {
                DeviceType.SWITCH,
                DeviceType.DIMMER_SWITCH,
                DeviceType.STAIRCASE_PUSHBUTTON,
                DeviceType.FAN_ISOLATOR_3P,
                DeviceType.PIR_OCCUPANCY_SENSOR,
            }
        ),
        "E-SWIT",
        True,
    ),
    (
        frozenset(
            {
                DeviceType.SOCKET_TWIN,
                DeviceType.EXTERIOR_SOCKET_IP65,
                DeviceType.SHAVER_SOCKET,
                DeviceType.KITCHEN_FCU,
            }
        ),
        "E-SOCK",
        True,
    ),
    (
        frozenset(
            {
                DeviceType.SPLIT_AC,
                DeviceType.VRV_OUTDOOR,
                DeviceType.VRV_INDOOR_ISOLATOR,
                DeviceType.HEAT_PUMP_OUTDOOR,
                DeviceType.HEAT_PUMP_HYDROBOX,
                DeviceType.UFH_MANIFOLD,
                DeviceType.ROOM_THERMOSTAT,
            }
        ),
        "E-AC",
        True,
    ),
    (frozenset({DeviceType.EAC_METER_CABINET, DeviceType.EARTH_PIT}), "E-EARTHING", False),
    (
        frozenset(
            {
                DeviceType.TELECOM_CABINET,
                DeviceType.DATA_RJ45,
                DeviceType.TV_OUTLET,
                DeviceType.WIFI_AP,
            }
        ),
        "E-ELV-DATA",
        True,
    ),
    (
        frozenset(
            {
                DeviceType.INTERCOM_OUTDOOR,
                DeviceType.INTERCOM_INDOOR,
                DeviceType.ALARM_PANEL,
                DeviceType.ALARM_PIR,
                DeviceType.ALARM_KEYPAD,
                DeviceType.ALARM_SIREN,
                DeviceType.CCTV_CAMERA,
            }
        ),
        "E-ELV-SEC",
        True,
    ),
    (
        frozenset(
            {
                DeviceType.SMOKE_DETECTOR,
                DeviceType.HEAT_DETECTOR,
                DeviceType.FIRE_ALARM_PANEL,
                DeviceType.FIRE_CALL_POINT,
                DeviceType.FIRE_SOUNDER,
            }
        ),
        "E-ELV-SMOKE",
        False,
    ),
    (frozenset({DeviceType.KNX_KEYPAD}), "E-KNX", True),
)


def _format_dxf_device_tag(dev: PlacedDevice) -> str:
    """Format canonical DXF callout tag for an electrical/ELV placed device."""
    if dev.label_is_custom and dev.label.strip():
        custom = dev.label.strip()[:32]
        if dev.circuit_id and ":" not in custom and not custom.startswith(dev.circuit_id):
            return f"{dev.circuit_id}:{custom}"
        return custom
    dt = dev.device_type
    if dt in _DXF_STATIC_DEVICE_TAGS:
        return _DXF_STATIC_DEVICE_TAGS[dt]
    short_id = dev.device_id.split("-")[-1]
    if dt in _DXF_SHORT_ID_TAG_TEMPLATES:
        return _DXF_SHORT_ID_TAG_TEMPLATES[dt].format(sid=short_id)

    cid = dev.circuit_id or "?"
    if dt == DeviceType.SMOKE_DETECTOR:
        return f"{dev.circuit_id or 'SD'}:SMOKE"
    if dt == DeviceType.HEAT_DETECTOR:
        return f"{dev.circuit_id or 'HD'}:HEAT"
    if dt == DeviceType.FIRE_ALARM_PANEL:
        return f"{dev.circuit_id or 'FA'}:FACP H+1500"
    if dt == DeviceType.FIRE_CALL_POINT:
        return f"{dev.circuit_id or 'FA'}:MCP H+1400"
    if dt == DeviceType.FIRE_SOUNDER:
        return f"{dev.circuit_id or 'FA'}:SND H+2300"
    if dt == DeviceType.EMERGENCY_LUMINAIRE:
        return f"{cid}:EM 3h"
    if dt == DeviceType.EXIT_SIGN:
        return f"{cid}:EXIT H+2300"
    if dt == DeviceType.SHAVER_SOCKET:
        return f"{cid}:SHV IP44 H+1200"
    if dt == DeviceType.PIR_OCCUPANCY_SENSOR:
        return f"{cid}:OCC-PIR"
    if dt == DeviceType.DIMMER_SWITCH:
        st = dev.switch_type or "1G-DIM"
        grp = dev.switch_group or "a"
        return f"{cid}:{short_id} {st}({grp})"
    if dt == DeviceType.STAIRCASE_PUSHBUTTON:
        return f"{cid}:PB-T H+1200"
    if dt == DeviceType.SHUTTER_SWITCH:
        return f"{cid}:SH H+1200"
    if dt == DeviceType.EV_WALLBOX:
        return f"{dev.circuit_id or 'EV'}:EV-WB H+1300"
    if dt == DeviceType.EV_SUB_DB:
        return f"{dev.circuit_id or 'EV'}:DB-EV IP65 H+1500"
    if dt == DeviceType.LIFT_ISOLATOR_3P:
        return f"{cid}:Q-LIFT 3P-LOCK H+1500"
    if dt == DeviceType.CO_JET_FAN:
        return f"{cid}:CO-FAN H+2600"
    if dt == DeviceType.SWITCH:
        st = dev.switch_type or "1G1W"
        grp = dev.switch_group or "a"
        h_sfx = " H+750" if abs(dev.mounting_height_mm - 750.0) < 10.0 else ""
        return f"{cid}:{short_id} {st}({grp}){h_sfx}"
    if dt == DeviceType.FAN_ISOLATOR_3P:
        return f"{cid}:3P-FAN H+2200"
    if dt in (
        DeviceType.LUMINAIRE,
        DeviceType.PENDANT_LIGHT,
        DeviceType.WALL_SCONCE,
        DeviceType.OUTDOOR_PIR_LIGHT,
        DeviceType.EXTERIOR_FACADE_LIGHT,
        DeviceType.GARDEN_BOLLARD,
    ):
        grp_s = f"({dev.switch_group})" if dev.switch_group else ""
        ip_s = f" {dev.ip_rating}" if dev.ip_rating != "IP20" else ""
        return f"{cid}:{short_id}{grp_s}{ip_s}"
    if dt == DeviceType.EXTERIOR_SOCKET_IP65:
        return f"{cid}:{short_id} IP65 H+{int(dev.mounting_height_mm)}"
    if dt == DeviceType.MIRROR_LIGHT:
        return f"{cid}:{short_id}(b) IP44 H+2000"
    if dt == DeviceType.EXHAUST_FAN:
        return f"{cid}:FAN(a) H+2400"
    if dt == DeviceType.COOKER_CONTROL_UNIT:
        return f"{cid}:45A-CCU H+1150"
    if dt == DeviceType.WATER_HEATER_DP_SWITCH:
        return f"{cid}:20A-DP H+1200"
    if dt in (DeviceType.SPLIT_AC, DeviceType.VRV_INDOOR_ISOLATOR):
        return f"{cid}:{short_id} H+2200"
    if dt == DeviceType.SOCKET_TWIN and dev.mounting_height_mm >= 1000.0:
        return f"{cid}:{short_id} H+{int(dev.mounting_height_mm)}"
    return f"{cid}:{short_id}"


def _dxf_device_block_layer_rot(dev: PlacedDevice) -> tuple[str, str, float]:
    """Return (block_name, dxf_layer, rotation_deg) for a placed device."""
    blk_name = _BLOCK_NAMES.get(dev.device_type, "CYELEC_APPL")
    if dev.device_type in (DeviceType.SWITCH, DeviceType.DIMMER_SWITCH):
        st = (dev.switch_type or "").upper()
        if "INT" in st:
            blk_name = "CYELEC_SWITCH_INT"
        elif "2W" in st and ("2G" in st or "3G" in st):
            blk_name = "CYELEC_SWITCH_2G2W"
        elif "2G" in st or "3G" in st:
            blk_name = "CYELEC_SWITCH_2G"
        elif "2W" in st:
            blk_name = "CYELEC_SWITCH_2W"

    for types, layer, use_wall_angle in _DXF_LAYER_GROUPS:
        if dev.device_type in types:
            rot = (
                dev.wall_angle_deg
                if (
                    use_wall_angle
                    or dev.rotation_is_manual
                    or dev.device_type == DeviceType.MIRROR_LIGHT
                )
                else 0.0
            )
            return blk_name, layer, rot
    return blk_name, "E-APPL", dev.wall_angle_deg


def _add_elv_interlink_curves(
    msp: Modelspace,
    active_devices: list[PlacedDevice],
    room_floor: dict[str, str],
    inv_scale: float,
) -> None:
    """Draw per-floor interlinked smoke/heat detector and KNX bus dashed arcs on E-103."""

    def _s(v_mm: float) -> float:
        return round(v_mm * inv_scale, 4)

    for types, layer, bulge in (
        (
            frozenset(
                {
                    DeviceType.SMOKE_DETECTOR,
                    DeviceType.HEAT_DETECTOR,
                    DeviceType.FIRE_ALARM_PANEL,
                    DeviceType.FIRE_CALL_POINT,
                    DeviceType.FIRE_SOUNDER,
                }
            ),
            "E-ELV-SMOKE",
            0.14,
        ),
        (frozenset({DeviceType.KNX_KEYPAD}), "E-KNX", -0.14),
    ):
        by_flr: dict[str, list[PlacedDevice]] = defaultdict(list)
        for d in active_devices:
            if d.device_type in types:
                by_flr[room_floor.get(d.room_id, "GF")].append(d)
        for flr_devs in by_flr.values():
            for a_d, b_d in itertools.pairwise(flr_devs):
                if (
                    math.hypot(
                        b_d.location_mm.x_mm - a_d.location_mm.x_mm,
                        b_d.location_mm.y_mm - a_d.location_mm.y_mm,
                    )
                    <= 8500.0
                ):
                    _add_dashed_curve(
                        msp,
                        (_s(a_d.location_mm.x_mm), _s(a_d.location_mm.y_mm)),
                        (_s(b_d.location_mm.x_mm), _s(b_d.location_mm.y_mm)),
                        layer=layer,
                        bulge_frac=bulge,
                        dash_count=7,
                    )


def _add_dxf_device_blocks(
    msp: Modelspace,
    spatial: SpatialLayoutResult,
    inv_scale: float,
    discipline: LayoutDiscipline,
    room_floor: dict[str, str],
    occupied_boxes: list[tuple[float, float, float, float]],
    trunk_callout_anchors: list[tuple[float, float, str, str]],
    cad_layers: CadLayerConfig | None = None,
) -> None:
    """Insert wall-rotated IEC 60617 / ELV blocks, switch arcs & de-collided circuit tags."""

    def _s(v_mm: float) -> float:
        return round(v_mm * inv_scale, 4)

    if discipline == "lighting":
        active_devices = [d for d in spatial.devices if d.device_type in _LIGHTING_DEVICE_TYPES]
    elif discipline == "power":
        active_devices = [d for d in spatial.devices if d.device_type in _POWER_DEVICE_TYPES]
    elif discipline == "elv":
        active_devices = [d for d in spatial.devices if d.device_type in _ELV_DEVICE_TYPES]
    else:
        active_devices = [
            d
            for d in spatial.devices
            if d.device_type in (_LIGHTING_DEVICE_TYPES | _POWER_DEVICE_TYPES)
        ]

    for dev in active_devices:
        x, y = _s(dev.location_mm.x_mm), _s(dev.location_mm.y_mm)
        rad = _s(125.0)
        occupied_boxes.append((x - rad, y - rad, x + rad, y + rad))

    for dev in active_devices:
        x, y = _s(dev.location_mm.x_mm), _s(dev.location_mm.y_mm)
        tag = _format_dxf_device_tag(dev)
        blk_name, default_layer, rot = _dxf_device_block_layer_rot(dev)
        layer = resolve_dxf_layer_for_device(
            dev.device_type,
            default_layer,
            device_id=dev.device_id,
            cad_layers=cad_layers,
        )
        msp.add_blockref(blk_name, (x, y), dxfattribs={"layer": layer, "rotation": rot})
        lx, ly = _place_decollided_label(x, y, tag, _s(60.0), occupied_boxes, inv_scale)
        msp.add_text(tag, dxfattribs={"layer": layer, "height": _s(60.0)}).set_placement((lx, ly))

    if discipline in ("combined", "lighting") and spatial.switch_legs:
        dev_by_id = {d.device_id: d for d in active_devices}
        for leg in spatial.switch_legs:
            sw_dev = dev_by_id.get(leg.switch_id)
            if sw_dev is None:
                continue
            p_sw = (_s(sw_dev.location_mm.x_mm), _s(sw_dev.location_mm.y_mm))
            for idx, tid in enumerate(leg.target_device_ids):
                t_dev = dev_by_id.get(tid)
                if t_dev is None:
                    continue
                if room_floor.get(t_dev.room_id, "GF") != room_floor.get(sw_dev.room_id, "GF"):
                    continue
                p_tgt = (_s(t_dev.location_mm.x_mm), _s(t_dev.location_mm.y_mm))
                bulge = 0.16 if idx % 2 == 0 else -0.16
                _add_dashed_curve(msp, p_sw, p_tgt, layer="E-SWIT-LEG", bulge_frac=bulge)

    if discipline == "elv":
        _add_elv_interlink_curves(msp, active_devices, room_floor, inv_scale)

    for cx, cy, callout, cond_layer in trunk_callout_anchors:
        lx, ly = _place_decollided_label(cx, cy, callout, _s(55.0), occupied_boxes, inv_scale)
        msp.add_text(callout, dxfattribs={"layer": cond_layer, "height": _s(55.0)}).set_placement(
            (lx, ly)
        )
