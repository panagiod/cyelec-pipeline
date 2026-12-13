"""Single-pass DXF entity scanner extracting wall lines, room polylines, texts & leaders."""

from __future__ import annotations

import contextlib
import itertools
import logging
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from ezdxf.document import Drawing
from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.entities.insert import Insert
from ezdxf.entities.lwpolyline import LWPolyline
from ezdxf.entities.polyline import Polyline
from ezdxf.entities.spline import Spline
from shapely.geometry import Point, Polygon

from cyelec.ingest.arch_symbols import ArchitecturalSign, classify_arch_block_or_element
from cyelec.ingest.dxf.geometry import (
    _arc_to_wcs_mm,
    _circle_center_wcs_mm,
    _extract_poly_coords,
    _extract_text_item,
    _flatten_spline_xy,
    _infer_unit_scale,
    _lwpolyline_points_wcs,
)
from cyelec.ingest.dxf.layers import (
    _APPLIANCE_CALLOUT_TOKENS,
    _FRIDGE_CALLOUT_TOKENS,
    _ROLE_DB,
    _ROLE_DOORS,
    _ROLE_FIXTURES,
    _ROLE_ROOMS,
    _ROLE_STAIRS,
    _ROLE_TEXT,
    _ROLE_WALLS,
    _ROLE_WINDOWS,
    _classify_furniture_hint,
    _FurnitureKind,
    _is_door_block_hint,
    _LayerRoleCache,
)
from cyelec.ingest.room_classifier import (
    clean_room_label,
)
from cyelec.models.building import (
    DxfLayerMapping,
    Point2D,
)
from cyelec.models.electrical import ReviewFlag
from cyelec.standards_loader import normalize_label
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)

_ROOM_ATTRIB_TAGS: frozenset[str] = frozenset(
    {
        "NAME",
        "ROOM",
        "ROOM_NAME",
        "ROOMNAME",
        "RM_NAME",
        "ROOM_TITLE",
        "SPACE",
        "SPACE_NAME",
        "LABEL",
        "TITLE",
        "DESC",
        "DESCRIPTION",
    }
)


@dataclass
class _DxfScanResult:
    """Extracted metric-scaled CAD primitives from the initial DXF modelspace pass."""

    scale: float
    room_raw_polys: list[Polygon]
    text_labels: list[tuple[str, Point, str]]
    leader_arrows: list[tuple[Point, Point]]
    fixture_polys: list[tuple[Polygon, str | None]]
    fixture_texts: list[tuple[str, Point]]
    furniture_polys: list[tuple[Polygon, _FurnitureKind]]
    wall_lines: list[tuple[Point2D, Point2D]]
    layer0_lines: list[tuple[Point2D, Point2D]]
    unmatched_lines: list[tuple[Point2D, Point2D]]
    door_arcs: list[tuple[Point2D, float, float, float]]
    fallback_door_arcs: list[tuple[Point2D, float, float, float]]
    door_leaves: list[tuple[Point2D, Point2D]]
    window_lines: list[tuple[Point2D, Point2D]]
    db_points: list[tuple[str, Point2D]]
    block_signs: list[ArchitecturalSign]
    symbol_lines: list[tuple[Point2D, Point2D]]
    symbol_arcs: list[tuple[Point2D, float, float, float]]
    symbol_circles: list[tuple[Point2D, float]]
    stair_lines: list[tuple[Point2D, Point2D]] = field(default_factory=list)
    opening_support_lines: list[tuple[Point2D, Point2D]] = field(default_factory=list)
    block_structural_lines: list[tuple[Point2D, Point2D]] = field(default_factory=list)
    _cached_cleaned_unmatched: tuple[int, int, list[tuple[Point2D, Point2D]]] | None = field(
        default=None, repr=False, compare=False
    )


_NON_STRUCTURAL_LAYER_TOKENS: tuple[str, ...] = (
    "HATCH",
    "TEXTUR",
    "DIM",
    "GRID",
    "AXIS",
    "ANNO",
    "TEXT",
    "NOTE",
    "PLANT",
    "TREE",
    "LAND",
    "FURN",
    "MUEBLE",
    "MOBILIAR",
    "EQUIP",
    "TITLE",
    "BORDER",
    "SHEET",
    "DEFPOINTS",
    "VIEWPORT",
    "SHAD",
    "SECT",
    "ELEV",
    "ROOF",
    "SYMB",
    "LEGEND",
    "AIR",
    "HVAC",
    "PIPE",
    "ELEC",
    "LIGHT",
    "POWER",
    "CLG",
    "CEIL",
    "STAIR",
)

_FURNITURE_BLOCK_EXCLUSION_TOKENS: tuple[str, ...] = (
    "TABLE",
    "DESK",
    "CHAIR",
    "BENCH",
    "SEAT",
    "FURN",
    "MUEBLE",
    "MOBILIAR",
    "EQUIP",
    "MED_",
    "PROC_",
)

_NON_STRUCTURAL_BLOCK_TOKENS: tuple[str, ...] = (
    "TITLE",
    "BORDER",
    "STAMP",
    "NORTH",
    "ARROW",
    "CALLOUT",
    "DETAIL",
    "KEYNOTE",
    "SCALE",
    "TREE",
    "PLANT",
    "CAR",
    "AUTO",
    "VEHIC",
    "PEOPLE",
    "PERSON",
    "SYM",
    "LEGEND",
    "TABLE",
    "CHAIR",
    "DESK",
    "SOFA",
    "BED",
    "TOILET",
    "WC",
    "BATH",
    "SHOWER",
    "SINK",
    "BASIN",
    "DOOR",
    "WIND",
)


def _is_non_structural_block_hint(hint_up: str) -> bool:
    """Return True when an INSERT block name represents furniture, symbols, or titleblocks."""
    if not hint_up:
        return False
    return any(tok in hint_up for tok in _NON_STRUCTURAL_BLOCK_TOKENS)


def _is_furniture_room_block(block_hint: str | None, poly_area_mm2: float) -> bool:
    """Skip furniture/equipment INSERT blocks accidentally placed on room-named layers."""
    if not block_hint:
        return False
    if poly_area_mm2 < 4_000_000.0:
        return True
    hint_up = block_hint.upper()
    if _classify_furniture_hint("", block_hint) is not None:
        return True
    return any(tok in hint_up for tok in _FURNITURE_BLOCK_EXCLUSION_TOKENS)


def _is_unmatched_structural_layer(layer_up: str) -> bool:
    """Return True if an unmatched CAD layer may carry architectural wall/partition linework."""
    if not layer_up or layer_up == "0":
        return False
    return not any(tok in layer_up for tok in _NON_STRUCTURAL_LAYER_TOKENS)


def _robust_coordinate_span(xs: list[float], ys: list[float]) -> float:
    """Compute extents span while resisting isolated survey/origin outliers (e.g. (0,0) + UTM)."""
    if not xs or not ys:
        return 0.0
    raw_span = max(max(xs) - min(xs), max(ys) - min(ys))
    if len(xs) >= 40 and len(ys) >= 40:
        sxs = sorted(xs)
        sys = sorted(ys)
        lo_i = max(0, int(len(sxs) * 0.04))
        hi_i = min(len(sxs) - 1, int(len(sxs) * 0.96))
        lo_y = max(0, int(len(sys) * 0.04))
        hi_y = min(len(sys) - 1, int(len(sys) * 0.96))
        core_span = max(sxs[hi_i] - sxs[lo_i], sys[hi_y] - sys[lo_y])
        if core_span > 1.0 and raw_span > core_span * 15.0:
            return core_span
    return raw_span


def _compute_dxf_scale(
    doc: Drawing,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    layer_mapping: DxfLayerMapping | None,
    flags: list[ReviewFlag],
    *,
    role_cache: _LayerRoleCache | None = None,
) -> float:
    """Compute raw coordinate span, door arc radii & metric text hints to infer mm scale."""
    roles = role_cache if role_cache is not None else _LayerRoleCache(layer_mapping)
    struct_xs: list[float] = []
    struct_ys: list[float] = []
    top_xs: list[float] = []
    top_ys: list[float] = []
    all_xs: list[float] = []
    all_ys: list[float] = []
    raw_arc_radii: list[float] = []
    fallback_arc_radii: list[float] = []
    sample_texts: list[str] = []
    struct_role_mask = _ROLE_ROOMS | _ROLE_WALLS | _ROLE_DOORS | _ROLE_WINDOWS
    for ent, layer_name, block_hint in resolved_entities:
        t = ent.dxftype()
        is_struct = block_hint is None and (
            (roles.mask(layer_name) & struct_role_mask) != 0
            or layer_name == "0"
            or _is_unmatched_structural_layer(layer_name.upper())
        )
        if t == "LINE":
            ex = (float(ent.dxf.start.x), float(ent.dxf.end.x))
            ey = (float(ent.dxf.start.y), float(ent.dxf.end.y))
            all_xs.extend(ex)
            all_ys.extend(ey)
            if block_hint is None:
                top_xs.extend(ex)
                top_ys.extend(ey)
                if is_struct:
                    struct_xs.extend(ex)
                    struct_ys.extend(ey)
        elif isinstance(ent, LWPolyline):
            for fx, fy in _lwpolyline_points_wcs(ent, scale=1.0):
                all_xs.append(fx)
                all_ys.append(fy)
                if block_hint is None:
                    top_xs.append(fx)
                    top_ys.append(fy)
                    if is_struct:
                        struct_xs.append(fx)
                        struct_ys.append(fy)
        elif isinstance(ent, Polyline):
            for v in ent.vertices:
                fx, fy = float(v.dxf.location.x), float(v.dxf.location.y)
                all_xs.append(fx)
                all_ys.append(fy)
                if block_hint is None:
                    top_xs.append(fx)
                    top_ys.append(fy)
                    if is_struct:
                        struct_xs.append(fx)
                        struct_ys.append(fy)
        elif isinstance(ent, Spline):
            for cp in ent.control_points:
                fx, fy = float(cp[0]), float(cp[1])
                all_xs.append(fx)
                all_ys.append(fy)
                if block_hint is None:
                    top_xs.append(fx)
                    top_ys.append(fy)
                    if is_struct:
                        struct_xs.append(fx)
                        struct_ys.append(fy)
        elif t == "ARC":
            r = float(ent.dxf.radius)
            hint_up = (block_hint or "").upper()
            if (roles.mask(layer_name) & _ROLE_DOORS) or _is_door_block_hint(hint_up):
                if r > 0.0:
                    raw_arc_radii.append(r)
            elif r > 0.0:
                sweep = (float(ent.dxf.end_angle) - float(ent.dxf.start_angle)) % 360.0
                if 75.0 <= sweep <= 105.0:
                    fallback_arc_radii.append(r)
        elif t in ("TEXT", "MTEXT") and len(sample_texts) < 60:
            txt = _extract_text_item(ent, 1.0)
            if txt is not None:
                sample_texts.append(txt[0])
    if len(struct_xs) >= 8:
        xs, ys = struct_xs, struct_ys
    elif len(top_xs) >= 8:
        xs, ys = top_xs, top_ys
    else:
        xs, ys = all_xs, all_ys
    span = _robust_coordinate_span(xs, ys)
    insunits = int(doc.header.get("$INSUNITS", 0))
    return _infer_unit_scale(
        insunits,
        span,
        flags,
        raw_door_arc_radii=raw_arc_radii or fallback_arc_radii,
        sample_texts=sample_texts,
    )


def _polyline_points_wcs(ent: Polyline, scale: float) -> list[tuple[float, float]]:
    """Extract scaled 2D WCS vertices from a legacy DXF 2D/3D POLYLINE entity."""
    if getattr(ent, "is_3d_polyline", False):
        return [
            (float(v.dxf.location.x) * scale, float(v.dxf.location.y) * scale) for v in ent.vertices
        ]
    try:
        ocs = ent.ocs()
        out: list[tuple[float, float]] = []
        for v in ent.vertices:
            w = ocs.to_wcs(v.dxf.location)
            out.append((float(w.x) * scale, float(w.y) * scale))
        return out
    except Exception:
        return [
            (float(v.dxf.location.x) * scale, float(v.dxf.location.y) * scale) for v in ent.vertices
        ]


def _append_hatch_boundary_segments(
    ent: DXFGraphic,
    scale: float,
    dest: list[tuple[Point2D, Point2D]],
    *,
    max_dest_len: int = 4000,
) -> None:
    """Extract outer polyline/edge boundary segments from a solid-filled wall HATCH."""
    if len(dest) >= max_dest_len:
        return
    paths = getattr(ent, "paths", None)
    if paths is None:
        return
    for path in paths:
        if len(dest) >= max_dest_len:
            break
        verts = getattr(path, "vertices", None)
        if verts and len(verts) >= 3:
            pts = [(float(v[0]) * scale, float(v[1]) * scale) for v in verts]
            for a, b in itertools.pairwise(pts):
                dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
            dest.append(
                (Point2D(x_mm=pts[-1][0], y_mm=pts[-1][1]), Point2D(x_mm=pts[0][0], y_mm=pts[0][1]))
            )
            continue
        edges = getattr(path, "edges", None)
        if edges:
            for edge in edges:
                if len(dest) >= max_dest_len:
                    break
                if getattr(edge, "EDGE_TYPE", "") == "LineEdge":
                    st = edge.start
                    en = edge.end
                    dest.append(
                        (
                            Point2D(x_mm=float(st[0]) * scale, y_mm=float(st[1]) * scale),
                            Point2D(x_mm=float(en[0]) * scale, y_mm=float(en[1]) * scale),
                        )
                    )


def _append_entity_segments(
    ent: DXFGraphic,
    scale: float,
    dest: list[tuple[Point2D, Point2D]],
    *,
    include_spline: bool = False,
    include_solids: bool = False,
) -> None:
    """Extract scaled WCS line segments from LINE, LWPOLYLINE, POLYLINE, MLINE, SPLINE & SOLID."""
    dtype = ent.dxftype()
    if dtype == "LINE":
        dest.append(
            (
                Point2D(x_mm=float(ent.dxf.start.x) * scale, y_mm=float(ent.dxf.start.y) * scale),
                Point2D(x_mm=float(ent.dxf.end.x) * scale, y_mm=float(ent.dxf.end.y) * scale),
            )
        )
    elif isinstance(ent, LWPolyline):
        pts = _lwpolyline_points_wcs(ent, scale=scale)
        for a, b in itertools.pairwise(pts):
            dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
        if ent.closed and len(pts) >= 3:
            dest.append(
                (Point2D(x_mm=pts[-1][0], y_mm=pts[-1][1]), Point2D(x_mm=pts[0][0], y_mm=pts[0][1]))
            )
    elif isinstance(ent, Polyline):
        p_pts = _polyline_points_wcs(ent, scale=scale)
        for a, b in itertools.pairwise(p_pts):
            dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
        if ent.is_closed and len(p_pts) >= 3:
            dest.append(
                (
                    Point2D(x_mm=p_pts[-1][0], y_mm=p_pts[-1][1]),
                    Point2D(x_mm=p_pts[0][0], y_mm=p_pts[0][1]),
                )
            )
    elif dtype == "MLINE":
        ve_fn = getattr(ent, "virtual_entities", None)
        if callable(ve_fn):
            try:
                for ve in ve_fn():
                    if isinstance(ve, DXFGraphic) and ve.dxftype() == "LINE":
                        _append_entity_segments(ve, scale, dest)
            except Exception:
                _logger.debug("Skipping non-explodable DXF MLINE entity.")
    elif include_spline and isinstance(ent, Spline):
        s_pts = _flatten_spline_xy(ent, scale)
        for a, b in itertools.pairwise(s_pts):
            dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
        if ent.closed and len(s_pts) >= 3:
            dest.append(
                (
                    Point2D(x_mm=s_pts[-1][0], y_mm=s_pts[-1][1]),
                    Point2D(x_mm=s_pts[0][0], y_mm=s_pts[0][1]),
                )
            )
    elif include_solids and dtype in ("SOLID", "TRACE", "3DFACE"):
        raw_corners = [ent.dxf.get(attr, None) for attr in ("vtx0", "vtx1", "vtx2", "vtx3")]
        # AutoCAD SOLID/TRACE order vertices in bow-tie order (0, 1, 3, 2); 3DFACE is (0, 1, 2, 3)
        if (
            dtype in ("SOLID", "TRACE")
            and raw_corners[2] is not None
            and raw_corners[3] is not None
        ):
            raw_corners = [raw_corners[0], raw_corners[1], raw_corners[3], raw_corners[2]]
        q_pts: list[tuple[float, float]] = []
        for c in raw_corners:
            if c is None:
                continue
            pt = (float(c.x) * scale, float(c.y) * scale)
            if not q_pts or abs(pt[0] - q_pts[-1][0]) > 1e-3 or abs(pt[1] - q_pts[-1][1]) > 1e-3:
                q_pts.append(pt)
        if len(q_pts) >= 3:
            for a, b in itertools.pairwise(q_pts):
                dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
            dest.append(
                (
                    Point2D(x_mm=q_pts[-1][0], y_mm=q_pts[-1][1]),
                    Point2D(x_mm=q_pts[0][0], y_mm=q_pts[0][1]),
                )
            )


def _extract_leader_entity(
    ent: DXFGraphic,
    layer: str,
    scale: float,
    leader_arrows: list[tuple[Point, Point]],
    text_labels: list[tuple[str, Point, str]],
) -> bool:
    """Handle DXF LEADER / MULTILEADER entities; return True if consumed."""
    dtype = ent.dxftype()
    if dtype == "LEADER":
        verts = list(getattr(ent, "vertices", []) or [])
        if len(verts) >= 2:
            tip_v, tail_v = verts[0], verts[-1]
            leader_arrows.append(
                (
                    Point(float(tip_v[0]) * scale, float(tip_v[1]) * scale),
                    Point(float(tail_v[0]) * scale, float(tail_v[1]) * scale),
                )
            )
        return True
    if dtype == "MULTILEADER":
        ctx = getattr(ent, "context", None)
        mtext_obj = getattr(ctx, "mtext", None) if ctx is not None else None
        ml_text = str(getattr(mtext_obj, "default_content", "") or "").strip()
        for ld in getattr(ctx, "leaders", []) or []:
            for line in getattr(ld, "lines", []) or []:
                verts = list(getattr(line, "vertices", []) or [])
                if verts:
                    tip_v = verts[0]
                    tail_v = getattr(ld, "last_leader_point", None) or verts[-1]
                    tip_pt = Point(float(tip_v[0]) * scale, float(tip_v[1]) * scale)
                    tail_pt = Point(float(tail_v[0]) * scale, float(tail_v[1]) * scale)
                    leader_arrows.append((tip_pt, tail_pt))
                    if ml_text:
                        text_labels.append((ml_text, tail_pt, layer))
        return True
    return False


def _record_dxf_text_or_appliance(
    ent: DXFGraphic,
    layer: str,
    layer_up: str,
    scale: float,
    layer_mapping: DxfLayerMapping | None,
    furniture_polys: list[tuple[Polygon, _FurnitureKind]],
    text_labels: list[tuple[str, Point, str]],
    *,
    role_mask: int | None = None,
) -> None:
    """Extract architectural room text labels and Greek fridge callout tokens."""
    dtype = ent.dxftype()
    is_furn_layer = any(tok in layer_up for tok in ("FURN", "FURNITURE", "JOINERY"))
    mask = role_mask if role_mask is not None else _LayerRoleCache(layer_mapping).mask(layer)
    if not (
        (mask & _ROLE_TEXT)
        or (
            dtype in ("TEXT", "MTEXT")
            and not (mask & _ROLE_FIXTURES)
            and not (mask & _ROLE_DB)
            and not is_furn_layer
        )
    ):
        return
    txt = _extract_text_item(ent, scale)
    if txt is None:
        return
    norm_tok = normalize_label(clean_room_label(txt[0]))
    if norm_tok in _APPLIANCE_CALLOUT_TOKENS:
        if norm_tok in _FRIDGE_CALLOUT_TOKENS:
            fx, fy = txt[1]
            furniture_polys.append(
                (
                    Polygon(
                        [
                            (fx - 300.0, fy - 300.0),
                            (fx + 300.0, fy - 300.0),
                            (fx + 300.0, fy + 300.0),
                            (fx - 300.0, fy + 300.0),
                        ]
                    ),
                    "fridge",
                )
            )
    else:
        text_labels.append((txt[0], Point(txt[1]), layer))


_MAX_SOURCE_BLOCK_HOPS = 16


def _compute_insert_bbox_mm(
    raw_ent: Insert,
    scale: float,
    *,
    virtual_entities: Iterable[DXFGraphic] | None = None,
) -> tuple[float, float, float, float]:
    """Compute world-space 2D bounding box (mm) of an AutoCAD INSERT block safely."""
    xs: list[float] = []
    ys: list[float] = []
    try:
        source_iter = raw_ent.virtual_entities() if virtual_entities is None else virtual_entities
        for ve in source_iter:
            vt = ve.dxftype()
            if vt == "LINE":
                xs.extend((float(ve.dxf.start.x) * scale, float(ve.dxf.end.x) * scale))
                ys.extend((float(ve.dxf.start.y) * scale, float(ve.dxf.end.y) * scale))
            elif isinstance(ve, LWPolyline):
                for px, py in _lwpolyline_points_wcs(ve, scale=scale):
                    xs.append(px)
                    ys.append(py)
            elif vt == "ARC":
                c_pt, r, _sa, _ea = _arc_to_wcs_mm(ve, scale)
                xs.extend((c_pt.x_mm - r, c_pt.x_mm + r))
                ys.extend((c_pt.y_mm - r, c_pt.y_mm + r))
            elif vt == "CIRCLE":
                c_pt = _circle_center_wcs_mm(ve, scale)
                r = float(ve.dxf.radius) * scale
                xs.extend((c_pt.x_mm - r, c_pt.x_mm + r))
                ys.extend((c_pt.y_mm - r, c_pt.y_mm + r))
            if len(xs) >= 120:
                break
    except Exception:
        _logger.debug("Using INSERT origin fallback for block bbox.")
    if xs and ys:
        minx, maxx = min(xs), max(xs)
        miny, maxy = min(ys), max(ys)
        if (maxx - minx) < 200.0:
            cx = (minx + maxx) * 0.5
            minx, maxx = cx - 200.0, cx + 200.0
        if (maxy - miny) < 200.0:
            cy = (miny + maxy) * 0.5
            miny, maxy = cy - 200.0, cy + 200.0
        return (minx, miny, maxx, maxy)
    ins = raw_ent.dxf.insert
    cx = float(ins.x) * scale
    cy = float(ins.y) * scale
    return (cx - 250.0, cy - 250.0, cx + 250.0, cy + 250.0)


def _index_resolved_insert_entities(
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    target_set: set[Insert],
) -> tuple[dict[Insert, list[DXFGraphic]], set[Insert], set[Insert]]:
    """Index already-exploded virtual entities back to top-level classified `Insert` objects."""
    direct_by_insert: dict[Insert, list[DXFGraphic]] = defaultdict(list)
    pt_counts: dict[Insert, int] = {}
    seen_inserts: set[Insert] = set()
    truncated_inserts: set[Insert] = set()

    for ent, _lay, _bh in resolved_entities:
        src = getattr(ent, "source_block_reference", None)
        if src is None:
            continue
        root: Insert | None = None
        if src in target_set:
            root = src
            seen_inserts.add(root)
            if pt_counts.get(root, 0) < 120:
                vt = ent.dxftype()
                if vt in ("LINE", "ARC", "CIRCLE"):
                    direct_by_insert[root].append(ent)
                    pt_counts[root] = pt_counts.get(root, 0) + 2
                elif isinstance(ent, LWPolyline):
                    direct_by_insert[root].append(ent)
                    with contextlib.suppress(Exception):
                        pt_counts[root] = pt_counts.get(root, 0) + len(ent)
        else:
            cur = getattr(src, "source_block_reference", None)
            for _ in range(_MAX_SOURCE_BLOCK_HOPS):
                if cur is None:
                    break
                if cur in target_set:
                    root = cur
                    seen_inserts.add(root)
                    break
                cur = getattr(cur, "source_block_reference", None)

        if root is not None and getattr(ent, "_cyelec_insert_truncated", False):
            truncated_inserts.add(root)

    return direct_by_insert, seen_inserts, truncated_inserts


def _is_empty_or_attdef_only_block(raw_ent: Insert) -> bool:
    """Return True if `raw_ent` references a defined block containing only ATTDEFs (or empty)."""
    try:
        blk = raw_ent.block()
    except Exception:
        return False
    if blk is None:
        return False
    return all(e.dxftype() == "ATTDEF" for e in blk)


def _scan_insert_blocks(
    doc: Drawing,
    scale: float,
    text_labels: list[tuple[str, Point, str]],
    block_signs: list[ArchitecturalSign],
    fixture_polys: list[tuple[Polygon, str | None]],
    furniture_polys: list[tuple[Polygon, _FurnitureKind]],
    *,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]] | None = None,
) -> None:
    """Extract room-tag ATTRIBs and ArchitecturalSigns from all modelspace INSERT blocks."""
    classified: list[tuple[Insert, str, ArchitecturalSign]] = []
    for raw_ent in doc.modelspace():
        if not isinstance(raw_ent, Insert):
            continue
        raw_layer = clean_utf8_text(str(getattr(raw_ent.dxf, "layer", "0") or "0"))
        bname = clean_utf8_text(str(getattr(raw_ent.dxf, "name", "") or "")).strip()

        for att in getattr(raw_ent, "attribs", None) or []:
            tag_up = clean_utf8_text(str(getattr(att.dxf, "tag", "") or "")).upper()
            val = clean_utf8_text(str(getattr(att.dxf, "text", "") or "")).strip()
            if val and tag_up in _ROOM_ATTRIB_TAGS:
                ins = getattr(att.dxf, "insert", None) or raw_ent.dxf.insert
                text_labels.append(
                    (val, Point(float(ins.x) * scale, float(ins.y) * scale), raw_layer)
                )

        if not bname or bname.startswith("*"):
            continue
        ins = raw_ent.dxf.insert
        probe_pt = Point2D(x_mm=round(float(ins.x) * scale, 1), y_mm=round(float(ins.y) * scale, 1))
        sign_probe = classify_arch_block_or_element(bname, probe_pt, layer=raw_layer)
        if sign_probe is not None:
            classified.append((raw_ent, bname, sign_probe))

    if not classified:
        return

    direct_by_insert: dict[Insert, list[DXFGraphic]] = {}
    seen_inserts: set[Insert] = set()
    truncated_inserts: set[Insert] = set()
    if resolved_entities is not None:
        target_set = {raw_ent for raw_ent, _, _ in classified}
        direct_by_insert, seen_inserts, truncated_inserts = _index_resolved_insert_entities(
            resolved_entities, target_set
        )

    for raw_ent, bname, sign_probe in classified:
        if raw_ent in seen_inserts and raw_ent not in truncated_inserts:
            minx, miny, maxx, maxy = _compute_insert_bbox_mm(
                raw_ent, scale, virtual_entities=direct_by_insert.get(raw_ent, ())
            )
        elif resolved_entities is not None and _is_empty_or_attdef_only_block(raw_ent):
            minx, miny, maxx, maxy = _compute_insert_bbox_mm(raw_ent, scale, virtual_entities=())
        else:
            minx, miny, maxx, maxy = _compute_insert_bbox_mm(raw_ent, scale)
        # Skip huge sheet-wide blocks (> 12 m span) mistaken for fixtures/furniture
        if (maxx - minx) > 12_000.0 or (maxy - miny) > 12_000.0:
            continue
        cx, cy = round((minx + maxx) * 0.5, 1), round((miny + maxy) * 0.5, 1)
        cent = Point2D(x_mm=cx, y_mm=cy)
        block_signs.append(
            ArchitecturalSign(
                sign_type=sign_probe.sign_type,
                room_vote=sign_probe.room_vote,
                weight=sign_probe.weight,
                centroid_mm=cent,
                evidence=sign_probe.evidence,
                fixture_hint=sign_probe.fixture_hint,
                furniture_hint=sign_probe.furniture_hint,
            )
        )
        bpoly = Polygon([(minx, miny), (maxx, miny), (maxx, maxy), (minx, maxy)])
        if bpoly.is_valid and 40_000.0 <= bpoly.area <= 15_000_000.0:
            if sign_probe.fixture_hint is not None:
                fixture_polys.append((bpoly, bname))
            elif sign_probe.furniture_hint is not None:
                furniture_polys.append((bpoly, sign_probe.furniture_hint))


def _maybe_record_fallback_door_arc(
    arc_ent: DXFGraphic,
    scale: float,
    fallback_door_arcs: list[tuple[Point2D, float, float, float]],
) -> None:
    """Append a quarter-turn door-sized ARC to `fallback_door_arcs` when unlayered."""
    center, r_mm, sa, ea = _arc_to_wcs_mm(arc_ent, scale)
    if not (550.0 <= r_mm <= 1300.0):
        return
    if 70.0 <= ((ea - sa) % 360.0) <= 110.0:
        fallback_door_arcs.append((center, r_mm, sa, ea))


def _record_symbol_primitives(
    ent: DXFGraphic,
    dtype: str,
    layer: str,
    layer_up: str,
    block_hint: str | None,
    role_mask: int,
    scale: float,
    symbol_circles: list[tuple[Point2D, float]],
    symbol_arcs: list[tuple[Point2D, float, float, float]],
    symbol_lines: list[tuple[Point2D, Point2D]],
    opening_support_lines: list[tuple[Point2D, Point2D]],
    stair_lines: list[tuple[Point2D, Point2D]],
) -> None:
    """Record bounded raw primitives for vector sign, glazing corroboration & stair detection."""
    if dtype == "CIRCLE" and len(symbol_circles) < 2500:
        r_mm = float(ent.dxf.radius) * scale
        if 20.0 <= r_mm <= 650.0:
            symbol_circles.append((_circle_center_wcs_mm(ent, scale), r_mm))
    elif dtype == "ARC":
        r_mm = float(ent.dxf.radius) * scale
        if len(symbol_arcs) < 2500 and 20.0 <= r_mm <= 650.0:
            symbol_arcs.append(_arc_to_wcs_mm(ent, scale))
    elif (
        dtype in ("LINE", "LWPOLYLINE", "POLYLINE")
        and len(symbol_lines) < 8000
        and not (role_mask & _ROLE_WALLS)
        and not any(tok in layer_up for tok in ("DIM", "GRID", "AXIS", "TITLE", "BORDER", "HATCH"))
    ):
        before = len(symbol_lines)
        _append_entity_segments(ent, scale, symbol_lines)
        # Collect non-furniture framing/glazing/track lines to corroborate wide wall openings
        if (
            len(opening_support_lines) < 6000
            and not any(
                tok in layer_up
                for tok in ("FURN", "MUEBLE", "MOBILIAR", "EQUIP", "TEXTUR", "STAIR", "PLANT")
            )
            and _classify_furniture_hint(layer, block_hint) is None
        ):
            opening_support_lines.extend(symbol_lines[before:])
    if dtype in ("LINE", "LWPOLYLINE", "POLYLINE") and (role_mask & _ROLE_STAIRS):
        _append_entity_segments(ent, scale, stair_lines)


def _match_untyped_furniture_texts(
    untyped_furniture_polys: list[Polygon],
    furniture_texts: list[tuple[str, Point]],
    furniture_polys: list[tuple[Polygon, _FurnitureKind]],
) -> None:
    """Classify untyped furniture polygons using enclosing or nearby (<400 mm) text labels."""
    for fpoly in untyped_furniture_polys:
        for ftxt, fpt in furniture_texts:
            if fpoly.contains(fpt) or fpoly.distance(fpt) < 400.0:
                fk = _classify_furniture_hint("", ftxt)
                if fk is not None:
                    furniture_polys.append((fpoly, fk))
                    break


def _scan_dxf_entities(
    doc: Drawing,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    layer_mapping: DxfLayerMapping | None,
    flags: list[ReviewFlag],
    *,
    scale_override: float | None = None,
) -> _DxfScanResult:
    """Pass 1: infer metric scale and extract rooms, walls, openings, fixtures & annotations."""
    role_cache = _LayerRoleCache(layer_mapping)
    scale = (
        scale_override
        if scale_override is not None
        else _compute_dxf_scale(doc, resolved_entities, layer_mapping, flags, role_cache=role_cache)
    )

    room_raw_polys: list[Polygon] = []
    text_labels: list[tuple[str, Point, str]] = []
    leader_arrows: list[tuple[Point, Point]] = []
    fixture_polys: list[tuple[Polygon, str | None]] = []
    fixture_texts: list[tuple[str, Point]] = []
    furniture_polys: list[tuple[Polygon, _FurnitureKind]] = []
    untyped_furniture_polys: list[Polygon] = []
    furniture_texts: list[tuple[str, Point]] = []
    wall_lines: list[tuple[Point2D, Point2D]] = []
    layer0_lines: list[tuple[Point2D, Point2D]] = []
    unmatched_lines: list[tuple[Point2D, Point2D]] = []
    block_structural_lines: list[tuple[Point2D, Point2D]] = []
    door_arcs: list[tuple[Point2D, float, float, float]] = []
    fallback_door_arcs: list[tuple[Point2D, float, float, float]] = []
    door_leaves: list[tuple[Point2D, Point2D]] = []
    window_lines: list[tuple[Point2D, Point2D]] = []
    db_points: list[tuple[str, Point2D]] = []
    block_signs: list[ArchitecturalSign] = []
    symbol_lines: list[tuple[Point2D, Point2D]] = []
    symbol_arcs: list[tuple[Point2D, float, float, float]] = []
    symbol_circles: list[tuple[Point2D, float]] = []
    stair_lines: list[tuple[Point2D, Point2D]] = []
    opening_support_lines: list[tuple[Point2D, Point2D]] = []

    _scan_insert_blocks(
        doc,
        scale,
        text_labels,
        block_signs,
        fixture_polys,
        furniture_polys,
        resolved_entities=resolved_entities,
    )

    for ent, layer, block_hint in resolved_entities:
        if _extract_leader_entity(ent, layer, scale, leader_arrows, text_labels):
            continue

        dtype = ent.dxftype()
        hint_up = (block_hint or "").upper()
        layer_up = layer.upper()
        role_mask = role_cache.mask(layer)

        # Record raw geometric primitives for architectural symbol detection (bounded for speed)
        _record_symbol_primitives(
            ent,
            dtype,
            layer,
            layer_up,
            block_hint,
            role_mask,
            scale,
            symbol_circles,
            symbol_arcs,
            symbol_lines,
            opening_support_lines,
            stair_lines,
        )

        captured_room_poly = False
        if role_mask & _ROLE_ROOMS:
            coords = _extract_poly_coords(ent, scale)
            if coords is not None:
                poly = Polygon(coords)
                if not poly.is_valid:
                    poly = poly.buffer(0.0)
                if (
                    isinstance(poly, Polygon)
                    and poly.area >= 500_000.0
                    and not _is_furniture_room_block(block_hint, float(poly.area))
                ):
                    room_raw_polys.append(poly)
                    captured_room_poly = True

        if captured_room_poly:
            pass
        elif role_mask & _ROLE_WALLS:
            if dtype == "HATCH":
                _append_hatch_boundary_segments(ent, scale, wall_lines)
            else:
                _append_entity_segments(
                    ent, scale, wall_lines, include_spline=True, include_solids=True
                )
        elif (role_mask & _ROLE_DOORS) or _is_door_block_hint(hint_up):
            if dtype == "ARC":
                door_arcs.append(_arc_to_wcs_mm(ent, scale))
            elif dtype in ("LINE", "LWPOLYLINE", "POLYLINE"):
                _append_entity_segments(ent, scale, door_leaves)
        elif role_mask & _ROLE_WINDOWS:
            if dtype in ("LINE", "LWPOLYLINE", "POLYLINE"):
                _append_entity_segments(ent, scale, window_lines)
            elif dtype == "ARC":
                _maybe_record_fallback_door_arc(ent, scale, fallback_door_arcs)
        elif (role_mask & _ROLE_DB) or any(
            tok in hint_up for tok in ("DB1", "MDB", "DIST_BOARD", "PANEL")
        ):
            coords = _extract_poly_coords(ent, scale)
            if coords is not None:
                c = Polygon(coords).centroid
                db_points.append((block_hint or "DB1", Point2D(x_mm=float(c.x), y_mm=float(c.y))))
            else:
                txt = _extract_text_item(ent, scale)
                if txt is not None:
                    db_points.append(
                        (txt[0].strip() or "DB1", Point2D(x_mm=txt[1][0], y_mm=txt[1][1]))
                    )
        elif (role_mask & _ROLE_FIXTURES) or any(
            tok in hint_up for tok in ("BATH", "SHOWER", "BASIN", "SINK", "WC", "TOILET")
        ):
            coords = _extract_poly_coords(ent, scale)
            if coords is not None:
                fpoly = Polygon(coords)
                if fpoly.is_valid and fpoly.area >= 40_000.0:
                    fixture_polys.append((fpoly, block_hint))
            else:
                txt = _extract_text_item(ent, scale)
                if txt is not None:
                    fixture_texts.append((txt[0], Point(txt[1])))
        elif (furn_kind := _classify_furniture_hint(layer, block_hint)) is not None:
            coords = _extract_poly_coords(ent, scale)
            if coords is not None:
                furn_poly = Polygon(coords)
                if not furn_poly.is_valid:
                    furn_poly = furn_poly.buffer(0.0)
                if isinstance(furn_poly, Polygon) and 80_000.0 <= furn_poly.area <= 15_000_000.0:
                    furniture_polys.append((furn_poly, furn_kind))
            else:
                txt = _extract_text_item(ent, scale)
                if txt is not None:
                    furniture_texts.append((txt[0], Point(txt[1])))
        elif any(
            tok in layer_up
            for tok in ("FURN", "FURNITURE", "JOINERY", "EQUIP", "MUEBLE", "MOBILIAR")
        ):
            coords = _extract_poly_coords(ent, scale)
            if coords is not None:
                furn_poly = Polygon(coords)
                if not furn_poly.is_valid:
                    furn_poly = furn_poly.buffer(0.0)
                if isinstance(furn_poly, Polygon) and 80_000.0 <= furn_poly.area <= 15_000_000.0:
                    untyped_furniture_polys.append(furn_poly)
            else:
                txt = _extract_text_item(ent, scale)
                if txt is not None:
                    furniture_texts.append((txt[0], Point(txt[1])))
        elif layer == "0" and not block_hint:
            if dtype == "ARC":
                _maybe_record_fallback_door_arc(ent, scale, fallback_door_arcs)
            else:
                _append_entity_segments(
                    ent, scale, layer0_lines, include_spline=True, include_solids=True
                )
        elif not block_hint and _is_unmatched_structural_layer(layer_up):
            if dtype == "ARC":
                _maybe_record_fallback_door_arc(ent, scale, fallback_door_arcs)
            else:
                _append_entity_segments(
                    ent, scale, unmatched_lines, include_spline=True, include_solids=True
                )
        elif (
            block_hint
            and not _is_non_structural_block_hint(hint_up)
            and (layer == "0" or _is_unmatched_structural_layer(layer_up))
            and len(block_structural_lines) < 12_000
        ):
            if dtype == "ARC":
                _maybe_record_fallback_door_arc(ent, scale, fallback_door_arcs)
            else:
                _append_entity_segments(
                    ent, scale, block_structural_lines, include_spline=True, include_solids=True
                )
        elif dtype == "ARC":
            _maybe_record_fallback_door_arc(ent, scale, fallback_door_arcs)

        _record_dxf_text_or_appliance(
            ent,
            layer,
            layer_up,
            scale,
            layer_mapping,
            furniture_polys,
            text_labels,
            role_mask=role_mask,
        )

    _match_untyped_furniture_texts(untyped_furniture_polys, furniture_texts, furniture_polys)

    return _DxfScanResult(
        scale=scale,
        room_raw_polys=room_raw_polys,
        text_labels=text_labels,
        leader_arrows=leader_arrows,
        fixture_polys=fixture_polys,
        fixture_texts=fixture_texts,
        furniture_polys=furniture_polys,
        wall_lines=wall_lines,
        layer0_lines=layer0_lines,
        unmatched_lines=unmatched_lines,
        door_arcs=door_arcs,
        fallback_door_arcs=fallback_door_arcs,
        door_leaves=door_leaves,
        window_lines=window_lines,
        db_points=db_points,
        block_signs=block_signs,
        symbol_lines=symbol_lines,
        symbol_arcs=symbol_arcs,
        symbol_circles=symbol_circles,
        stair_lines=stair_lines,
        opening_support_lines=opening_support_lines,
        block_structural_lines=block_structural_lines,
    )
