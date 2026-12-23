"""DXF polygon/text geometry extraction, unit scale inference & wall cavity polygonization."""

from __future__ import annotations

import contextlib
import logging
import math
import re
from typing import Literal

from ezdxf.entities.arc import Arc
from ezdxf.entities.dxfgfx import DXFGraphic
from ezdxf.entities.lwpolyline import LWPolyline
from ezdxf.entities.mtext import MText
from ezdxf.entities.polyline import Polyline
from ezdxf.entities.spline import Spline
from ezdxf.entities.text import Text
from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import polygonize, snap, unary_union
from shapely.prepared import PreparedGeometry, prep
from shapely.strtree import STRtree

from cyelec.ingest.dxf.layers import _INSUNITS_TO_MM
from cyelec.ingest.messy_cad_recovery import (
    strip_mtext_formatting,
)
from cyelec.models.building import (
    BuildingType,
    Point2D,
    Room,
    RoomType,
)
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.standards_loader import normalize_label
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)
_METRIC_MM_DIM_RE = re.compile(
    r"\b[1-9]\d{3}\s*[x×]\s*[1-9]\d{3}\b|\b\d{4}\s*mm\b",
    flags=re.IGNORECASE,
)


def _is_default_ocs(entity: DXFGraphic) -> bool:
    """Return True when an entity uses standard WCS extrusion (0, 0, +1)."""
    ext = entity.dxf.get("extrusion", None)
    if ext is None:
        return True
    return abs(float(ext.x)) < 1e-6 and abs(float(ext.y)) < 1e-6 and float(ext.z) > 0.0


def _lwpolyline_points_wcs(entity: LWPolyline, scale: float = 1.0) -> list[tuple[float, float]]:
    """Return scaled 2D WCS vertices of a DXF LWPOLYLINE (with arc flattening & mirrored OCS)."""
    if getattr(entity, "has_arc", False):
        try:
            from ezdxf import path as ezpath

            tol = max(1.0, 15.0 / max(scale, 1e-6))
            # ezdxf.path.make_path already transforms OCS -> WCS for mirrored extrusions
            flat = [
                (float(pt.x) * scale, float(pt.y) * scale)
                for pt in ezpath.make_path(entity).flattening(distance=tol)
            ]
            if (
                getattr(entity, "closed", False)
                and len(flat) >= 2
                and math.hypot(flat[0][0] - flat[-1][0], flat[0][1] - flat[-1][1]) < 1e-4
            ):
                flat.pop()
            if len(flat) >= 2:
                return flat
        except Exception:
            _logger.debug("Falling back to raw LWPOLYLINE vertices after arc flattening error.")

    raw = list(entity.get_points("xy"))
    if _is_default_ocs(entity):
        return [(float(x) * scale, float(y) * scale) for x, y in raw]
    try:
        ocs = entity.ocs()
        elev = float(entity.dxf.get("elevation", 0.0))
        out: list[tuple[float, float]] = []
        for x, y in raw:
            w = ocs.to_wcs((float(x), float(y), elev))
            out.append((float(w.x) * scale, float(w.y) * scale))
        return out
    except Exception:
        return [(float(x) * scale, float(y) * scale) for x, y in raw]


def _arc_to_wcs_mm(entity: DXFGraphic, scale: float) -> tuple[Point2D, float, float, float]:
    """Return (center_mm, radius_mm, start_deg, end_deg) in WCS with CCW sweep orientation."""
    r_mm = float(entity.dxf.radius) * scale
    if _is_default_ocs(entity) or not isinstance(entity, Arc):
        return (
            Point2D(
                x_mm=float(entity.dxf.center.x) * scale,
                y_mm=float(entity.dxf.center.y) * scale,
            ),
            r_mm,
            float(entity.dxf.start_angle),
            float(entity.dxf.end_angle),
        )
    try:
        ocs = entity.ocs()
        wcs_c = ocs.to_wcs(entity.dxf.center)
        sp_wcs = entity.start_point
        ep_wcs = entity.end_point
        sa = math.degrees(math.atan2(float(sp_wcs.y - wcs_c.y), float(sp_wcs.x - wcs_c.x))) % 360.0
        ea = math.degrees(math.atan2(float(ep_wcs.y - wcs_c.y), float(ep_wcs.x - wcs_c.x))) % 360.0
        ext = entity.dxf.get("extrusion", None)
        if ext is not None and float(ext.z) < 0.0:
            sa, ea = ea, sa
        return (
            Point2D(x_mm=float(wcs_c.x) * scale, y_mm=float(wcs_c.y) * scale),
            r_mm,
            sa,
            ea,
        )
    except Exception:
        return (
            Point2D(
                x_mm=float(entity.dxf.center.x) * scale,
                y_mm=float(entity.dxf.center.y) * scale,
            ),
            r_mm,
            float(entity.dxf.start_angle),
            float(entity.dxf.end_angle),
        )


def _circle_center_wcs_mm(entity: DXFGraphic, scale: float) -> Point2D:
    """Return WCS 2D center (mm) of a DXF CIRCLE (correctly handling mirrored OCS)."""
    if _is_default_ocs(entity):
        return Point2D(
            x_mm=float(entity.dxf.center.x) * scale,
            y_mm=float(entity.dxf.center.y) * scale,
        )
    try:
        wcs_c = entity.ocs().to_wcs(entity.dxf.center)
        return Point2D(x_mm=float(wcs_c.x) * scale, y_mm=float(wcs_c.y) * scale)
    except Exception:
        return Point2D(
            x_mm=float(entity.dxf.center.x) * scale,
            y_mm=float(entity.dxf.center.y) * scale,
        )


def _flatten_spline_xy(entity: Spline, scale: float) -> list[tuple[float, float]]:
    """Flatten a DXF SPLINE entity into scaled 2D vertices (mm)."""
    try:
        dist = max(0.02, 50.0 / max(scale, 1e-6))
        return [(float(v.x) * scale, float(v.y) * scale) for v in entity.flattening(dist)]
    except Exception:
        return [(float(p[0]) * scale, float(p[1]) * scale) for p in entity.control_points]


def _extract_poly_coords(entity: DXFGraphic, scale: float) -> list[tuple[float, float]] | None:
    pts: list[tuple[float, float]] = []
    if isinstance(entity, LWPolyline):
        raw = _lwpolyline_points_wcs(entity, scale=1.0)
        if len(raw) < 3:
            return None
        is_closed = bool(entity.closed) or (
            math.hypot(raw[0][0] - raw[-1][0], raw[0][1] - raw[-1][1]) < 1e-3
        )
        if not is_closed:
            return None
        pts = [(x * scale, y * scale) for x, y in raw]
    elif isinstance(entity, Polyline):
        if _is_default_ocs(entity) or getattr(entity, "is_3d_polyline", False):
            raw_v = [(float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices]
        else:
            try:
                ocs = entity.ocs()
                raw_v = [
                    (float(w.x), float(w.y))
                    for v in entity.vertices
                    for w in (ocs.to_wcs(v.dxf.location),)
                ]
            except Exception:
                raw_v = [
                    (float(v.dxf.location.x), float(v.dxf.location.y)) for v in entity.vertices
                ]
        if len(raw_v) < 3:
            return None
        is_closed = bool(entity.is_closed) or (
            math.hypot(raw_v[0][0] - raw_v[-1][0], raw_v[0][1] - raw_v[-1][1]) < 1e-3
        )
        if not is_closed:
            return None
        pts = [(x * scale, y * scale) for x, y in raw_v]
    elif isinstance(entity, Spline):
        raw_s = _flatten_spline_xy(entity, scale)
        if len(raw_s) < 3:
            return None
        is_closed = bool(entity.closed) or (
            math.hypot(raw_s[0][0] - raw_s[-1][0], raw_s[0][1] - raw_s[-1][1]) < 25.0
        )
        if not is_closed:
            return None
        pts = raw_s
    else:
        return None

    if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-3:
        pts = pts[:-1]
    return pts if len(pts) >= 3 else None


def _extract_text_item(entity: DXFGraphic, scale: float) -> tuple[str, tuple[float, float]] | None:
    if isinstance(entity, MText):
        raw = clean_utf8_text(str(entity.plain_text())).strip()
        text = strip_mtext_formatting(raw) or raw
        ins = entity.dxf.insert
        return (text, (float(ins.x) * scale, float(ins.y) * scale)) if text else None
    if isinstance(entity, Text):
        raw = clean_utf8_text(str(entity.dxf.text)).strip()
        text = strip_mtext_formatting(raw) or raw
        halign = int(entity.dxf.get("halign", 0))
        valign = int(entity.dxf.get("valign", 0))
        if (halign != 0 or valign != 0) and entity.dxf.hasattr("align_point"):
            pt = entity.dxf.align_point
        else:
            pt = entity.dxf.insert
        if not _is_default_ocs(entity):
            with contextlib.suppress(Exception):
                pt = entity.ocs().to_wcs(pt)
        return (text, (float(pt.x) * scale, float(pt.y) * scale)) if text else None
    return None


def _infer_unit_scale(
    insunits: int,
    raw_extents_max: float,
    flags: list[ReviewFlag],
    *,
    raw_door_arc_radii: list[float] | None = None,
    sample_texts: list[str] | None = None,
) -> float:
    radii = raw_door_arc_radii or []
    median_arc = sorted(radii)[len(radii) // 2] if radii else 0.0

    if insunits in _INSUNITS_TO_MM:
        declared_scale = _INSUNITS_TO_MM[insunits]
        # AutoCAD templates in India/Europe frequently leave default $INSUNITS=1 (inches) on
        # metric millimetre drawings (e.g. '3000 X 4000' room dimensions, span > 6000 units).
        if insunits == 1 and raw_extents_max > 6000.0:
            has_mm_text = any(_METRIC_MM_DIM_RE.search(t) for t in (sample_texts or ()))
            if (
                has_mm_text
                or median_arc >= 500.0
                or (raw_extents_max > 12_000.0 and not (18.0 <= median_arc <= 48.0))
            ):
                flags.append(
                    ReviewFlag(
                        code="DXF_SCALE_AUTO_CORRECTED",
                        severity=ReviewSeverity.WARNING,
                        category="geometry",
                        message=(
                            f"DXF declared $INSUNITS=1 (inches) but geometry span "
                            f"({raw_extents_max:.0f} units) and metric annotations indicate "
                            "millimetres; auto-corrected to 1 mm/unit. Verify drawing scale."
                        ),
                    )
                )
                return 1.0

        # AutoCAD default imperial template frequently leaves $INSUNITS=1 (inches) on metric
        # metre-drawn plans (e.g. 12-40 m building span -> 12-40 raw units, door arcs 0.6-1.2 m).
        # Scaled by 25.4 mm/in, <100 units collapses to <2.54 m (impossible for any real building).
        if insunits == 1 and (
            (0.45 <= median_arc <= 1.50 and raw_extents_max < 500.0)
            or (0.0 < raw_extents_max < 100.0 and not (18.0 <= median_arc <= 48.0))
        ):
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS=1 (inches) but building span is "
                        f"{raw_extents_max:.1f} units (median door arc {median_arc:.2f}); "
                        "auto-corrected to metres (1000 mm/unit). Verify drawing scale."
                    ),
                )
            )
            return 1000.0

        # AutoCAD drawings in inches/mm occasionally leave $INSUNITS=2 (feet), inflating a 25 m
        # building into >500 m (>1600 ft). Auto-correct using door arc radii or span.
        if insunits == 2 and raw_extents_max > 1800.0:
            if 18.0 <= median_arc <= 48.0 or raw_extents_max <= 12_000.0:
                corr_scale, corr_name = 25.4, "inches"
            else:
                corr_scale, corr_name = 1.0, "millimetres"
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS=2 (feet) but span is {raw_extents_max:.0f} units "
                        f"(>{raw_extents_max * 0.3048:.0f} m); auto-corrected to {corr_name} "
                        f"({corr_scale:g} mm/unit). Verify drawing scale."
                    ),
                )
            )
            return corr_scale

        # AutoCAD drawings in metres are occasionally saved with $INSUNITS=5 (cm), collapsing a
        # 20 m building to 200 mm. Correct to metres (1000 mm/unit) when scaled span < 1.5 m.
        if insunits == 5 and 0.0 < raw_extents_max < 150.0:
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS=5 (cm) but building span is only "
                        f"{raw_extents_max:.1f} units (<1.5 m scaled); auto-corrected to "
                        "metres (1000 mm/unit). Verify drawing scale."
                    ),
                )
            )
            return 1000.0

        # Drawings drafted in mm occasionally declare $INSUNITS=5 (cm), inflating a 30 m building
        # into 300 m (or showing >=450-unit door arcs). Auto-correct back to millimetres.
        if insunits == 5 and (median_arc >= 450.0 or raw_extents_max > 25_000.0):
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS=5 (cm) but building span is "
                        f"{raw_extents_max:.0f} units (median door arc {median_arc:.0f}); "
                        "auto-corrected to millimetres (1 mm/unit). Verify drawing scale."
                    ),
                )
            )
            return 1.0

        # AutoCAD / ArchiCAD / FreeCAD / ezdxf templates frequently declare $INSUNITS=6 (metres)
        # while the floorplan is actually drafted in millimetres or centimetres (e.g. 2500-60000
        # raw units -> 2.5-60 km if scaled by 1000!). Auto-correct when span > 600 m or arcs >= 40,
        # UNLESS metre door arcs (0.45-1.50 m) prove it is a multi-sheet/site drawing in metres.
        if (
            insunits == 6
            and not (0.45 <= median_arc <= 1.50)
            and (raw_extents_max > 600.0 or median_arc >= 40.0)
        ):
            has_mm_text = any(_METRIC_MM_DIM_RE.search(t) for t in (sample_texts or ()))
            if median_arc >= 450.0 or raw_extents_max >= 2500.0 or has_mm_text:
                corr_scale, corr_name = 1.0, "millimetres"
            elif 40.0 <= median_arc < 450.0 or raw_extents_max < 2500.0:
                corr_scale, corr_name = 10.0, "centimetres"
            else:
                corr_scale, corr_name = 1.0, "millimetres"
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS=6 (metres) but building span is "
                        f"{raw_extents_max:.0f} units (median door arc {median_arc:.1f}); "
                        f"auto-corrected to {corr_name} ({corr_scale:g} mm/unit). "
                        "Verify drawing scale."
                    ),
                )
            )
            return corr_scale

        # Sanity check: real architectural buildings span >= 3000 mm (3.0 m).
        # AutoCAD files often leave $INSUNITS=4 (mm) even when drawn in inches, cm, or metres.
        if declared_scale == 1.0 and 0.0 < raw_extents_max < 2500.0:
            if (0.45 <= median_arc <= 1.50 and raw_extents_max < 1200.0) or (
                raw_extents_max < 100.0
            ):
                scale, guessed = 1000.0, "metres"
            elif 18.0 <= median_arc <= 42.0:
                scale, guessed = 25.4, "inches"
            else:
                scale, guessed = 10.0, "centimetres"
            flags.append(
                ReviewFlag(
                    code="DXF_SCALE_AUTO_CORRECTED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"DXF declared $INSUNITS={insunits} (mm) but building span is only "
                        f"{raw_extents_max:.1f} units (median door arc {median_arc:.1f}); "
                        f"auto-corrected to {guessed} ({scale:g} mm/unit). Verify drawing scale."
                    ),
                )
            )
            return scale
        return declared_scale

    if raw_extents_max <= 0.0:
        return 1.0
    if (0.45 <= median_arc <= 1.50 and raw_extents_max < 1200.0) or raw_extents_max < 100.0:
        scale, guessed = 1000.0, "metres"
    elif 18.0 <= median_arc <= 42.0 and raw_extents_max < 2500.0:
        scale, guessed = 25.4, "inches"
    elif raw_extents_max < 2500.0:
        scale, guessed = 10.0, "centimetres"
    else:
        scale, guessed = 1.0, "millimetres"
    flags.append(
        ReviewFlag(
            code="DXF_UNITLESS_INFERRED",
            severity=ReviewSeverity.WARNING,
            category="geometry",
            message=(
                f"DXF $INSUNITS={insunits} is unitless/unsupported; inferred {guessed} "
                f"(scale={scale:g} mm/unit) from geometry span {raw_extents_max:.1f}. "
                "Verify drawing scale."
            ),
        )
    )
    return scale


def _classify_fixture_type(
    label: str | None,
    poly: Polygon,
    room_is_wet: bool,
) -> Literal["bathtub", "shower_tray", "basin", "wc", "sink"]:
    if label:
        norm = normalize_label(label)
        if any(k in norm for k in ("bathtub", "bath", "μπανιερα", "mpaniera")):
            return "bathtub"
        if any(k in norm for k in ("shower", "ντους", "ντουζιερα", "ntoys", "ntous")):
            return "shower_tray"
        if any(k in norm for k in ("basin", "washbasin", "νιπτηρ", "niptir")):
            return "basin"
        if any(k in norm for k in ("sink", "νεροχυτ", "neroxyt")):
            return "sink"
        if any(k in norm for k in ("wc", "toilet", "λεκαν")):
            return "wc"

    minx, miny, maxx, maxy = poly.bounds
    dims = sorted([maxx - minx, maxy - miny])
    short_mm, long_mm = dims[0], dims[1]
    if room_is_wet:
        if long_mm >= 1350.0 and 550.0 <= short_mm <= 1050.0:
            return "bathtub"
        if 650.0 <= short_mm <= 1250.0 and 650.0 <= long_mm <= 1350.0:
            return "shower_tray"
        return "basin"
    return "sink"


def _infer_building_type(rooms: list[Room]) -> BuildingType:
    types = [r.normalized_type for r in rooms]
    type_set = set(types)
    bed_count = sum(1 for t in types if t in (RoomType.MASTER_BEDROOM, RoomType.BEDROOM))
    office_count = sum(
        1 for t in types if t in (RoomType.OPEN_OFFICE, RoomType.MEETING_ROOM, RoomType.SERVER_ROOM)
    )
    retail_count = sum(1 for t in types if t == RoomType.RETAIL_FLOOR)
    warehouse_count = sum(1 for t in types if t == RoomType.WAREHOUSE)
    plant_count = sum(1 for t in types if t == RoomType.PLANT_ROOM)

    has_commercial_core = (office_count + retail_count + warehouse_count) > 0
    has_lift = RoomType.LIFT_SHAFT in type_set
    has_parking = bool(type_set & {RoomType.PARKING_PILOTIS, RoomType.UNDERGROUND_GARAGE})
    has_communal_core = bool(type_set & {RoomType.COMMON_LOBBY, RoomType.METER_ROOM})
    has_stair = RoomType.STAIRWELL in type_set
    distinct_kitchens = sum(
        1 for r in rooms if r.normalized_type in (RoomType.KITCHEN, RoomType.KITCHEN_LIVING)
    )

    if not has_commercial_core and (
        (has_lift and (has_communal_core or has_parking or has_stair or bed_count > 0))
        or (has_parking and (has_communal_core or has_stair))
        or (has_communal_core and distinct_kitchens >= 2)
    ):
        return BuildingType.APARTMENT_BLOCK

    if bed_count == 0:
        if warehouse_count > 0 and warehouse_count >= office_count:
            return BuildingType.WORKSHOP
        if retail_count > 0 and retail_count >= office_count:
            return BuildingType.SHOP
        if office_count > 0:
            return BuildingType.OFFICE
        if has_communal_core or has_stair:
            return (
                BuildingType.APARTMENT_BLOCK
                if (has_lift or has_parking)
                else BuildingType.COMMON_AREA_SMALL
            )
        if plant_count > 0:
            return BuildingType.WORKSHOP

    if bed_count >= 3:
        return BuildingType.APARTMENT_3BED_PLUS
    if bed_count == 2:
        return BuildingType.APARTMENT_2BED
    if bed_count == 1:
        return BuildingType.APARTMENT_1BED
    return BuildingType.STUDIO


class _RoomSpatialIndex:
    """Amortized `STRtree` + lazy `PreparedGeometry` index matching `_find_containing_room`."""

    __slots__ = ("_polys", "_prepped", "_rids", "_tree")

    def __init__(self, room_polys: list[tuple[str, Polygon]]) -> None:
        self._rids: list[str] = [rid for rid, _ in room_polys]
        self._polys: list[Polygon] = [poly for _, poly in room_polys]
        self._prepped: list[PreparedGeometry | None] = [None] * len(self._polys)
        self._tree: STRtree | None = STRtree(self._polys) if self._polys else None

    def find(self, pt: Point, *, max_fallback_dist_mm: float = 1500.0) -> str | None:
        """Return lowest-index containing/touching room ID, else nearest within fallback cap."""
        tree = self._tree
        if tree is None or pt.is_empty:
            return None
        px, py = float(pt.x), float(pt.y)
        if not (math.isfinite(px) and math.isfinite(py)):
            return None

        # Pass 1: exact contains/touches in ascending list order (runs even if fallback < 0 or NaN)
        for idx in sorted(int(i) for i in tree.query(pt)):
            prepped = self._prepped[idx]
            if prepped is None:
                prepped = prep(self._polys[idx])
                self._prepped[idx] = prepped
            if prepped.contains(pt) or prepped.touches(pt):
                return self._rids[idx]

        # Pass 2: nearest distance with strict `<` tie-break (avoids Shapely 2.2 nearest bugs)
        if math.isnan(max_fallback_dist_mm) or max_fallback_dist_mm < 0.0:
            return None
        if math.isinf(max_fallback_dist_mm):
            candidates: list[int] | range = range(len(self._polys))
        else:
            ulp_scale = max(abs(px), abs(py), max_fallback_dist_mm, 1.0)
            pad = max_fallback_dist_mm + math.ulp(ulp_scale) * 4.0
            x0, y0, x1, y1 = px - pad, py - pad, px + pad, py + pad
            if math.isfinite(x0) and math.isfinite(y0) and math.isfinite(x1) and math.isfinite(y1):
                candidates = sorted(int(i) for i in tree.query(shapely_box(x0, y0, x1, y1)))
            else:
                candidates = range(len(self._polys))

        best_rid: str | None = None
        best_dist = float("inf")
        for idx in candidates:
            d = float(self._polys[idx].distance(pt))
            if d < best_dist:
                best_dist = d
                best_rid = self._rids[idx]
        return best_rid if best_dist <= max_fallback_dist_mm else None


def _find_containing_room(
    pt: Point,
    room_polys: list[tuple[str, Polygon]],
    *,
    max_fallback_dist_mm: float = 1500.0,
    room_index: _RoomSpatialIndex | None = None,
) -> str | None:
    if room_index is not None:
        return room_index.find(pt, max_fallback_dist_mm=max_fallback_dist_mm)
    for rid, poly in room_polys:
        if poly.contains(pt) or poly.touches(pt):
            return rid
    best_rid: str | None = None
    best_dist = float("inf")
    for rid, poly in room_polys:
        d = float(poly.distance(pt))
        if d < best_dist:
            best_dist = d
            best_rid = rid
    return best_rid if best_dist <= max_fallback_dist_mm else None


def _extract_wall_cavities(
    lines: list[LineString],
    *,
    buffer_mm: float = 140.0,
    subtract_thin_mm: float = 0.0,
) -> list[Polygon]:
    """Morphological wall-cavity extractor for double-line walls and doorless partition gaps."""
    if not lines:
        return []
    jstyle = "bevel" if len(lines) > 250 else "mitre"
    from shapely.geometry import MultiLineString

    try:
        mls = MultiLineString(lines)
        wall_band = mls.buffer(buffer_mm, quad_segs=2, join_style=jstyle)
        wall_thin = (
            mls.buffer(subtract_thin_mm, quad_segs=2, join_style=jstyle)
            if subtract_thin_mm > 0.0 and len(lines) <= 900
            else None
        )
    except GEOSException:
        mls = MultiLineString([set_precision(ln, 10.0) for ln in lines])
        wall_band = make_valid(mls.buffer(buffer_mm, quad_segs=2, join_style="bevel"))
        wall_thin = None

    geoms = list(wall_band.geoms) if hasattr(wall_band, "geoms") else [wall_band]
    cavities: list[Polygon] = []
    for geom in geoms:
        if not isinstance(geom, Polygon):
            continue
        for interior in geom.interiors:
            hole = Polygon(interior)
            try:
                expanded = hole.buffer(max(10.0, buffer_mm - 20.0), quad_segs=2, join_style=jstyle)
                if wall_thin is not None:
                    expanded = expanded.difference(wall_thin)
            except GEOSException:
                expanded = make_valid(set_precision(hole, 10.0)).buffer(
                    max(10.0, buffer_mm - 20.0), quad_segs=2, join_style="bevel"
                )
            if hasattr(expanded, "geoms"):
                poly_parts = [g for g in expanded.geoms if isinstance(g, Polygon)]
                if not poly_parts:
                    continue
                expanded = max(poly_parts, key=lambda g: g.area)
            if isinstance(expanded, Polygon) and expanded.is_valid:
                simplified = expanded.simplify(25.0, preserve_topology=True)
                if (
                    isinstance(simplified, Polygon)
                    and simplified.is_valid
                    and 1.2e6 <= simplified.area <= 5e8
                ):
                    cavities.append(simplified)
    return cavities


def _is_wall_cavity_sliver(poly: Polygon) -> bool:
    """Return True if a polygon is a hollow double-line wall cavity (<=560 mm thick everywhere).

    Eroding by 280 mm completely erases 150-550 mm masonry wall strips and hollow perimeter rings
    while preserving every real architectural room (even a narrow 0.85 m WC or 0.90 m corridor).
    """
    try:
        core = poly.buffer(-280.0, quad_segs=1, join_style="mitre")
    except GEOSException:
        core = make_valid(set_precision(poly, 10.0)).buffer(-280.0, quad_segs=1, join_style="bevel")
    if core.is_empty:
        return True
    return float(core.area) < 120_000.0


def _dedup_dense_lines(lines: list[LineString], max_lines: int = 2400) -> list[LineString]:
    """Deduplicate overlapping CAD strokes on a 25 mm grid and retain longest structural walls."""
    seen: set[tuple[int, int, int, int]] = set()
    kept: list[LineString] = []
    for ln in lines:
        if ln.length < 120.0:
            continue
        coords = list(ln.coords)
        if len(coords) < 2:
            continue
        q0 = (round(coords[0][0] / 25.0), round(coords[0][1] / 25.0))
        q1 = (round(coords[-1][0] / 25.0), round(coords[-1][1] / 25.0))
        if q0 == q1:
            continue
        key = (q0[0], q0[1], q1[0], q1[1]) if q0 <= q1 else (q1[0], q1[1], q0[0], q0[1])
        if key in seen:
            continue
        seen.add(key)
        kept.append(ln)
    if len(kept) > max_lines:
        kept.sort(key=lambda seg: seg.length, reverse=True)
        kept = kept[:max_lines]
    return kept


def _is_labeled_compact_room(
    poly: Polygon,
    text_labels: list[tuple[str, Point, str]] | None,
) -> bool:
    """Return True if a compact (0.38-1.20 m²) enclosed room contains a valid room label."""
    if not text_labels or poly.area < 380_000.0:
        return False
    bx0, by0, bx1, by1 = poly.bounds
    bw, bh = bx1 - bx0, by1 - by0
    short_d, long_d = min(bw, bh), max(bw, bh)
    if short_d < 450.0 or (long_d / max(short_d, 1.0)) > 3.8:
        return False
    from cyelec.ingest.room_classifier import (
        clean_room_label,
        is_architectural_note_or_titleblock,
        is_non_habitable_void_label,
    )

    for raw_t, pt, _lay in text_labels:
        if not (poly.contains(pt) or poly.touches(pt)):
            continue
        if is_architectural_note_or_titleblock(raw_t) or is_non_habitable_void_label(raw_t):
            continue
        if clean_room_label(raw_t):
            return True
    return False


def _run_poly_pass(
    seg_lines: list[LineString],
    is_dense: bool,
    text_labels: list[tuple[str, Point, str]] | None = None,
) -> list[Polygon]:
    """Node, snap, and polygonize wall/opening lines into candidate room polygons."""
    try:
        merged_l = unary_union(seg_lines)
        if is_dense and len(seg_lines) > 950:
            noded_l = unary_union(set_precision(merged_l, 25.0))
        else:
            snap_tol = 65.0 if len(seg_lines) > 450 else 80.0
            snapped_l = snap(merged_l, merged_l, snap_tol)
            noded_l = unary_union(snapped_l)
    except GEOSException:
        noded_l = unary_union([set_precision(ln, 25.0) for ln in seg_lines])

    return [
        p
        for p in polygonize(noded_l)
        if isinstance(p, Polygon)
        and (
            (1_200_000.0 <= p.area <= 5e8 and not _is_wall_cavity_sliver(p))
            or (380_000.0 <= p.area < 1_200_000.0 and _is_labeled_compact_room(p, text_labels))
        )
    ]


def _polygonize_rooms_from_walls(
    wall_lines: list[tuple[Point2D, Point2D]],
    door_arcs: list[tuple[Point2D, float, float, float]],
    window_lines: list[tuple[Point2D, Point2D]],
    door_leaves: list[tuple[Point2D, Point2D]] | None = None,
    *,
    flags: list[ReviewFlag] | None = None,
    all_lines: list[tuple[Point2D, Point2D]] | None = None,
    opening_support_lines: list[tuple[Point2D, Point2D]] | None = None,
    text_labels: list[tuple[str, Point, str]] | None = None,
) -> list[Polygon]:
    """Derive closed room polygons from wall + doorway + window segments when A-ROOM is absent."""
    from cyelec.ingest.arch_room_geometry import (
        bridge_architectural_openings,
        filter_non_room_polygons,
        strip_sheet_frame_and_titleblock_lines,
    )

    clean_walls = strip_sheet_frame_and_titleblock_lines(wall_lines, text_labels)
    lines: list[LineString] = []
    for p0, p1 in clean_walls:
        if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 10.0:
            lines.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
    for p0, p1 in window_lines:
        if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 10.0:
            lines.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
    for p0, p1 in door_leaves or []:
        if math.hypot(p1.x_mm - p0.x_mm, p1.y_mm - p0.y_mm) >= 10.0:
            lines.append(LineString([(p0.x_mm, p0.y_mm), (p1.x_mm, p1.y_mm)]))
    # Seal doorway wall openings along both start and end rays of each swing arc, extending
    # 160 mm past hinge/strike jambs so rays reliably bridge 150-250 mm double-wall cavities.
    for center, radius, start_ang, end_ang in door_arcs:
        for ang in (start_ang, end_ang):
            rad = math.radians(ang)
            cos_a, sin_a = math.cos(rad), math.sin(rad)
            start_x = center.x_mm - 160.0 * cos_a
            start_y = center.y_mm - 160.0 * sin_a
            end_x = center.x_mm + (radius + 160.0) * cos_a
            end_y = center.y_mm + (radius + 160.0) * sin_a
            lines.append(LineString([(start_x, start_y), (end_x, end_y)]))

    if not lines:
        return []

    # Guard against dense raw PDF-to-DXF vector clouds (>600 segments) where O(V^2) GEOS snap stalls
    dense_raw = len(lines) > 600
    if dense_raw:
        orig_count = len(lines)
        deduped = _dedup_dense_lines(lines, max_lines=2400)
        if len(deduped) >= 30:
            lines = deduped
        elif len(lines) > 2400:
            lines.sort(key=lambda ln: ln.length, reverse=True)
            lines = lines[:2400]
        if flags is not None and len(lines) < orig_count:
            flags.append(
                ReviewFlag(
                    code="RAW_DENSE_GEOMETRY_SIMPLIFIED",
                    severity=ReviewSeverity.WARNING,
                    category="geometry",
                    message=(
                        f"Dense unlayered CAD/PDF vector input ({orig_count} segments) filtered "
                        f"to {len(lines)} structural wall candidates (>=120 mm) to prevent "
                        "polygonization timeout. Prefer clean layered AutoCAD DXF/DWG input."
                    ),
                )
            )

    raw_polys = _run_poly_pass(lines, dense_raw, text_labels)

    # Architectural door-jamb & glazed-opening closure: bridge open/un-arced doorways (500-1550 mm)
    # and glazing-supported wide sliding doors/windows (1550-5500 mm) without distorting corridors!
    if len(clean_walls) >= 12 and len(lines) <= 2600:
        jamb_bridges = bridge_architectural_openings(
            clean_walls, support_lines=opening_support_lines
        )
        if jamb_bridges:
            jamb_polys = _run_poly_pass(lines + jamb_bridges, dense_raw, text_labels)
            jamb_clean = filter_non_room_polygons(
                jamb_polys, all_lines=all_lines, text_labels=text_labels
            )
            base_clean = filter_non_room_polygons(
                raw_polys, all_lines=all_lines, text_labels=text_labels
            )
            # Adopt jamb-bridged rooms when they genuinely recover more rooms or more building area
            if len(jamb_clean) > len(base_clean) or (
                jamb_clean
                and len(jamb_clean) >= len(base_clean)
                and sum(p.area for p in jamb_clean) > sum(p.area for p in base_clean) * 1.12
            ):
                raw_polys = jamb_clean
                if flags is not None:
                    flags.append(
                        ReviewFlag(
                            code="DOOR_JAMB_OPENINGS_BRIDGED",
                            severity=ReviewSeverity.INFO,
                            category="geometry",
                            message=(
                                f"Closed {len(jamb_bridges)} un-arced architectural doorway "
                                f"jamb gap(s) to recover {len(jamb_clean)} enclosed room(s)."
                            ),
                        )
                    )

    if len(raw_polys) < 2 and len(lines) <= 2600:
        cavities = [
            p
            for p in _extract_wall_cavities(lines, buffer_mm=140.0)
            if not _is_wall_cavity_sliver(p)
        ]
        if len(cavities) > len(raw_polys):
            raw_polys = cavities

    # Morphological doorway-gap closing (<= 960 mm door openings) when drawing has no door
    # geometry OR walls severely under-segmented due to open/unbridged interior doorways.
    has_doors = bool(door_arcs or door_leaves)
    allow_door_bridge = len(lines) <= 2600 and len(raw_polys) < (12 if dense_raw else 40)
    if allow_door_bridge and ((not has_doors) or (len(raw_polys) <= 6 and len(clean_walls) >= 20)):
        bridged = [
            p
            for p in _extract_wall_cavities(lines, buffer_mm=480.0, subtract_thin_mm=80.0)
            if not _is_wall_cavity_sliver(p)
        ]
        ref_lines = all_lines if all_lines is not None else clean_walls
        bridged_clean = filter_non_room_polygons(
            bridged, all_lines=ref_lines, text_labels=text_labels
        )
        raw_clean = filter_non_room_polygons(
            raw_polys, all_lines=ref_lines, text_labels=text_labels
        )
        raw_area = sum(p.area for p in raw_clean)
        bridged_area = sum(p.area for p in bridged_clean)
        improved_count = len(bridged_clean) > len(raw_clean) and (
            raw_area <= 0.0 or bridged_area >= 0.70 * raw_area
        )
        improved_area = (
            not has_doors and len(bridged_clean) >= 2 and bridged_area > max(raw_area * 1.35, 10e6)
        )
        if improved_count or improved_area:
            raw_polys = bridged_clean
            if flags is not None:
                flags.append(
                    ReviewFlag(
                        code="DOORWAY_GAPS_MORPHOLOGICALLY_BRIDGED",
                        severity=ReviewSeverity.INFO,
                        category="geometry",
                        message=(
                            f"Bridged open/doorless partition gaps (<= 960 mm) morphologically "
                            f"to separate {len(bridged_clean)} enclosed room polygon(s). "
                            "Verify room boundaries."
                        ),
                    )
                )

    # Secondary wide-doorway closing pass (<= 1160 mm) ONLY when standard closing still left <=1
    # room or tiny area on a genuine multi-segment floorplan (e.g. wide imperial/archway openings).
    if (
        len(lines) <= 2600
        and len(clean_walls) >= 15
        and (len(raw_polys) <= 1 or sum(p.area for p in raw_polys) < 8_000_000.0)
    ):
        wide_bridged = [
            p
            for p in _extract_wall_cavities(lines, buffer_mm=580.0, subtract_thin_mm=80.0)
            if not _is_wall_cavity_sliver(p)
        ]
        if len(wide_bridged) > len(raw_polys) or (
            wide_bridged
            and sum(p.area for p in wide_bridged) > sum(p.area for p in raw_polys) * 1.5
        ):
            raw_polys = wide_bridged

    if not raw_polys:
        return []

    # Guard against O(P^2) containment checks on uncleaned raw PDF/hatch vector dumps
    if len(raw_polys) > 150:
        raw_polys.sort(key=lambda p: p.area, reverse=True)
        raw_polys = raw_polys[:150]

    # Prune outer-shell wrappers, sheet margins, plot yards, titleblock cells & O.T.S. voids
    return filter_non_room_polygons(
        raw_polys,
        all_lines=all_lines if all_lines is not None else clean_walls,
        text_labels=text_labels,
    )
