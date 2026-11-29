"""Single-pass DXF entity scanner extracting wall lines, room polylines, texts & leaders."""

from __future__ import annotations

import itertools
import logging
from dataclasses import dataclass

from ezdxf.document import Drawing
from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.entities.lwpolyline import LWPolyline
from ezdxf.entities.spline import Spline
from shapely.geometry import Point, Polygon

from cyelec.ingest.dxf.geometry import (
    _extract_poly_coords,
    _extract_text_item,
    _flatten_spline_xy,
    _infer_unit_scale,
)
from cyelec.ingest.dxf.layers import (
    _APPLIANCE_CALLOUT_TOKENS,
    _FRIDGE_CALLOUT_TOKENS,
    _classify_furniture_hint,
    _FurnitureKind,
    _role_matches,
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

_logger = logging.getLogger(__name__)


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


_NON_STRUCTURAL_LAYER_TOKENS: tuple[str, ...] = (
    "HATCH",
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
    "EQUIP",
    "MED_",
    "PROC_",
)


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


def _compute_dxf_scale(
    doc: Drawing,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    layer_mapping: DxfLayerMapping | None,
    flags: list[ReviewFlag],
) -> float:
    """Compute raw coordinate span, door arc radii & metric text hints to infer mm scale."""
    top_xs: list[float] = []
    top_ys: list[float] = []
    all_xs: list[float] = []
    all_ys: list[float] = []
    raw_arc_radii: list[float] = []
    fallback_arc_radii: list[float] = []
    sample_texts: list[str] = []
    for ent, layer_name, block_hint in resolved_entities:
        t = ent.dxftype()
        if t == "LINE":
            ex = (float(ent.dxf.start.x), float(ent.dxf.end.x))
            ey = (float(ent.dxf.start.y), float(ent.dxf.end.y))
            all_xs.extend(ex)
            all_ys.extend(ey)
            if block_hint is None:
                top_xs.extend(ex)
                top_ys.extend(ey)
        elif isinstance(ent, LWPolyline):
            for px, py in ent.get_points("xy"):
                fx, fy = float(px), float(py)
                all_xs.append(fx)
                all_ys.append(fy)
                if block_hint is None:
                    top_xs.append(fx)
                    top_ys.append(fy)
        elif isinstance(ent, Spline):
            for cp in ent.control_points:
                fx, fy = float(cp[0]), float(cp[1])
                all_xs.append(fx)
                all_ys.append(fy)
                if block_hint is None:
                    top_xs.append(fx)
                    top_ys.append(fy)
        elif t == "ARC":
            r = float(ent.dxf.radius)
            if _role_matches(layer_name, "doors", layer_mapping):
                raw_arc_radii.append(r)
            elif r > 0.0 and block_hint is None:
                sweep = (float(ent.dxf.end_angle) - float(ent.dxf.start_angle)) % 360.0
                if 75.0 <= sweep <= 105.0:
                    fallback_arc_radii.append(r)
        elif t in ("TEXT", "MTEXT") and len(sample_texts) < 60:
            txt = _extract_text_item(ent, 1.0)
            if txt is not None:
                sample_texts.append(txt[0])
    xs = top_xs if len(top_xs) >= 8 else all_xs
    ys = top_ys if len(top_ys) >= 8 else all_ys
    span = max((max(xs) - min(xs)) if xs else 0.0, (max(ys) - min(ys)) if ys else 0.0)
    insunits = int(doc.header.get("$INSUNITS", 0))
    return _infer_unit_scale(
        insunits,
        span,
        flags,
        raw_door_arc_radii=raw_arc_radii or fallback_arc_radii,
        sample_texts=sample_texts,
    )


def _append_entity_segments(
    ent: DXFGraphic,
    scale: float,
    dest: list[tuple[Point2D, Point2D]],
    *,
    include_spline: bool = False,
) -> None:
    """Extract scaled line segments from LINE, LWPolyline, and optionally Spline entities."""
    dtype = ent.dxftype()
    if dtype == "LINE":
        dest.append(
            (
                Point2D(x_mm=float(ent.dxf.start.x) * scale, y_mm=float(ent.dxf.start.y) * scale),
                Point2D(x_mm=float(ent.dxf.end.x) * scale, y_mm=float(ent.dxf.end.y) * scale),
            )
        )
    elif isinstance(ent, LWPolyline):
        pts = [(float(x) * scale, float(y) * scale) for x, y in ent.get_points("xy")]
        for a, b in itertools.pairwise(pts):
            dest.append((Point2D(x_mm=a[0], y_mm=a[1]), Point2D(x_mm=b[0], y_mm=b[1])))
        if ent.closed and len(pts) >= 3:
            dest.append(
                (Point2D(x_mm=pts[-1][0], y_mm=pts[-1][1]), Point2D(x_mm=pts[0][0], y_mm=pts[0][1]))
            )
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
) -> None:
    """Extract architectural room text labels and Greek fridge callout tokens."""
    dtype = ent.dxftype()
    is_furn_layer = any(tok in layer_up for tok in ("FURN", "FURNITURE", "JOINERY"))
    if not (
        _role_matches(layer, "text", layer_mapping)
        or (
            dtype in ("TEXT", "MTEXT")
            and not _role_matches(layer, "fixtures", layer_mapping)
            and not _role_matches(layer, "db", layer_mapping)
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


def _scan_dxf_entities(
    doc: Drawing,
    resolved_entities: list[tuple[DXFGraphic, str, str | None]],
    layer_mapping: DxfLayerMapping | None,
    flags: list[ReviewFlag],
) -> _DxfScanResult:
    """Pass 1: infer metric scale and extract rooms, walls, openings, fixtures & annotations."""
    msp = doc.modelspace()
    scale = _compute_dxf_scale(doc, resolved_entities, layer_mapping, flags)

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
    door_arcs: list[tuple[Point2D, float, float, float]] = []
    fallback_door_arcs: list[tuple[Point2D, float, float, float]] = []
    door_leaves: list[tuple[Point2D, Point2D]] = []
    window_lines: list[tuple[Point2D, Point2D]] = []
    db_points: list[tuple[str, Point2D]] = []

    def _maybe_record_fallback_door_arc(arc_ent: DXFGraphic) -> None:
        r_mm = float(arc_ent.dxf.radius) * scale
        if not (600.0 <= r_mm <= 1250.0):
            return
        sa = float(arc_ent.dxf.start_angle)
        ea = float(arc_ent.dxf.end_angle)
        if 75.0 <= ((ea - sa) % 360.0) <= 105.0:
            fallback_door_arcs.append(
                (
                    Point2D(
                        x_mm=float(arc_ent.dxf.center.x) * scale,
                        y_mm=float(arc_ent.dxf.center.y) * scale,
                    ),
                    r_mm,
                    sa,
                    ea,
                )
            )

    for raw_ent in msp:
        if raw_ent.dxftype() == "INSERT":
            raw_layer = str(getattr(raw_ent.dxf, "layer", "0") or "0")
            if _role_matches(raw_layer, "text", layer_mapping):
                for att in getattr(raw_ent, "attribs", None) or []:
                    tag_up = str(getattr(att.dxf, "tag", "") or "").upper()
                    val = str(getattr(att.dxf, "text", "") or "").strip()
                    if val and tag_up in ("NAME", "ROOM", "ROOM_NAME", "LABEL", "TITLE"):
                        ins = raw_ent.dxf.insert
                        text_labels.append(
                            (val, Point(float(ins.x) * scale, float(ins.y) * scale), raw_layer)
                        )

    for ent, layer, block_hint in resolved_entities:
        if _extract_leader_entity(ent, layer, scale, leader_arrows, text_labels):
            continue

        dtype = ent.dxftype()
        hint_up = (block_hint or "").upper()
        layer_up = layer.upper()

        if _role_matches(layer, "rooms", layer_mapping):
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
        elif _role_matches(layer, "walls", layer_mapping):
            _append_entity_segments(ent, scale, wall_lines, include_spline=True)
        elif _role_matches(layer, "doors", layer_mapping) or "DOOR" in hint_up:
            if dtype == "ARC":
                center = Point2D(
                    x_mm=float(ent.dxf.center.x) * scale,
                    y_mm=float(ent.dxf.center.y) * scale,
                )
                door_arcs.append(
                    (
                        center,
                        float(ent.dxf.radius) * scale,
                        float(ent.dxf.start_angle),
                        float(ent.dxf.end_angle),
                    )
                )
            elif dtype == "LINE":
                _append_entity_segments(ent, scale, door_leaves)
        elif _role_matches(layer, "windows", layer_mapping):
            if dtype == "LINE":
                _append_entity_segments(ent, scale, window_lines)
            elif dtype == "ARC":
                _maybe_record_fallback_door_arc(ent)
        elif _role_matches(layer, "db", layer_mapping) or any(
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
        elif _role_matches(layer, "fixtures", layer_mapping) or any(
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
        elif any(tok in layer_up for tok in ("FURN", "FURNITURE", "JOINERY", "EQUIP")):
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
                _maybe_record_fallback_door_arc(ent)
            else:
                _append_entity_segments(ent, scale, layer0_lines, include_spline=True)
        elif not block_hint and _is_unmatched_structural_layer(layer_up):
            if dtype == "ARC":
                _maybe_record_fallback_door_arc(ent)
            else:
                _append_entity_segments(ent, scale, unmatched_lines, include_spline=True)

        _record_dxf_text_or_appliance(
            ent, layer, layer_up, scale, layer_mapping, furniture_polys, text_labels
        )

    for fpoly in untyped_furniture_polys:
        for ftxt, fpt in furniture_texts:
            if fpoly.contains(fpt) or fpoly.distance(fpt) < 400.0:
                fk = _classify_furniture_hint("", ftxt)
                if fk is not None:
                    furniture_polys.append((fpoly, fk))
                    break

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
    )
