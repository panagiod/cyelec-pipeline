"""Schema-safe IFC2x3/IFC4/IFC4X3 geometry, storey mapping & wall-fallback extraction helpers."""

from __future__ import annotations

import logging
import math
import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Any

import numpy as np
import shapely
from shapely import GEOSException, make_valid, set_precision
from shapely.geometry import MultiPoint, MultiPolygon, Polygon
from shapely.ops import unary_union

from cyelec.ingest.arch_symbols import ArchitecturalSign, classify_arch_block_or_element
from cyelec.ingest.room_classifier import is_non_habitable_void_label
from cyelec.models.building import Point2D, RoomType
from cyelec.standards_loader import normalize_label
from cyelec.text_clean import clean_utf8_text

_logger = logging.getLogger(__name__)

_SANITARY_HINT_RE = re.compile(
    r"bath|shower|basin|lavatory|sink|wc|toilet|urinal|bidet|sanitar|dusche|wanne|"
    r"waschbeck|grab\s*bar",
    flags=re.IGNORECASE,
)

_NON_HABITABLE_SPACE_RE = re.compile(
    r"^(?:roof|dach|luftraum|void|shaft|schacht|plenum|crawl\s*space|foundation|footing|"
    r"parapet|attic\s+void|open\s+down|open\s+to\s+below)(?:[\s\-_/0-9a-z]*)$",
    flags=re.IGNORECASE,
)


def safe_ifc_by_type(ifc_file: Any, *type_names: str) -> list[Any]:
    """Query IFC entities safely across IFC2x3, IFC4 & IFC4X3 without schema RuntimeErrors."""
    out: list[Any] = []
    seen_ids: set[int] = set()
    for tname in type_names:
        try:
            entities = ifc_file.by_type(tname)
        except RuntimeError:
            continue
        for ent in entities:
            eid = int(ent.id())
            if eid not in seen_ids:
                seen_ids.add(eid)
                out.append(ent)
    return out


def is_non_habitable_ifc_space(label: str) -> bool:
    """Return True for non-room BIM spaces (roof volumes, air shafts, double-height voids)."""
    if is_non_habitable_void_label(label):
        return True
    norm = normalize_label(label)
    if not norm:
        return False
    if any(tok in norm for tok in ("luftraum", "open down", "open to below", "pipe shaft")):
        return True
    return bool(_NON_HABITABLE_SPACE_RE.match(norm))


def get_ifc_storey(elem: Any) -> Any | None:
    """Resolve the enclosing IfcBuildingStorey for an IfcSpace, IfcWall, or terminal."""
    cur = elem
    for _ in range(4):
        if cur is None:
            return None
        if cur.is_a("IfcBuildingStorey"):
            return cur
        contained = getattr(cur, "ContainedInStructure", None) or ()
        if contained:
            rel = contained[0]
            struct = getattr(rel, "RelatingStructure", None)
            if struct is not None:
                cur = struct
                continue
        decomposed = getattr(cur, "Decomposes", None) or ()
        if decomposed:
            rel = decomposed[0]
            parent = getattr(rel, "RelatingObject", None)
            if parent is not None:
                cur = parent
                continue
        break
    return None


def _storey_elevation_m(storey: Any, unit_scale_m: float) -> float:
    elev = getattr(storey, "Elevation", None)
    if elev is None:
        return 0.0
    try:
        return float(elev) * unit_scale_m
    except (TypeError, ValueError):
        return 0.0


def build_ifc_storey_codes(
    ifc_file: Any,
    unit_scale_m: float,
) -> tuple[dict[int, str], list[str]]:
    """Map IfcBuildingStorey IDs -> canonical ordered Cyprus floor codes (B1, GF, 1F, 2F...)."""
    storeys = safe_ifc_by_type(ifc_file, "IfcBuildingStorey")
    if not storeys:
        return {}, ["GF"]

    sorted_storeys = sorted(
        storeys,
        key=lambda st: (_storey_elevation_m(st, unit_scale_m), str(getattr(st, "Name", "") or "")),
    )

    codes_by_id: dict[int, str] = {}
    ordered_codes: list[str] = []
    used: set[str] = set()
    above_idx = 0
    below_idx = 0
    gf_from_one_based = False

    for st in sorted_storeys:
        name = str(getattr(st, "Name", "") or getattr(st, "LongName", "") or "").strip()
        norm = normalize_label(name)
        elev = _storey_elevation_m(st, unit_scale_m)

        if any(k in norm for k in ("roof", "parapet", "dachboden", "στεγ", "δωμα")):
            base = "RF"
        elif any(k in norm for k in ("foundation", "footing", "fundament", "θεμελ")):
            base = "FDN"
        elif any(k in norm for k in ("basement", "keller", "untergeschoss", "sous", "υπογει")):
            below_idx += 1
            base = f"B{below_idx}"
        elif any(k in norm for k in ("erdgeschoss", "ground", "rdc", "rez", "begane", "ισογει")):
            base = "GF"
        elif any(k in norm for k in ("dachgeschoss", "attic", "penthouse", "σοφιτ")):
            base = "AT"
        elif any(k in norm for k in ("mezzanine", "μεσοπατ")):
            base = "MZ"
        elif elev < -0.5:
            below_idx += 1
            base = f"B{below_idx}"
        else:
            m_lvl = re.search(
                r"\b(?:level|floor|ebene|og|obergeschoss|storey|story)\s*0?(\d+)\b|"
                r"\b(\d+)\.?\s*(?:og|obergeschoss|st|nd|rd|th|floor|level|etage)\b",
                norm,
            )
            if m_lvl:
                n = int(m_lvl.group(1) or m_lvl.group(2))
                if n == 0:
                    base = "GF"
                elif n == 1 and "GF" not in used and elev <= 0.5:
                    base = "GF"
                    gf_from_one_based = True
                elif n == 1 and ("obergeschoss" in norm or "GF" in used):
                    base = "1F"
                elif (
                    gf_from_one_based
                    and ("level" in norm or "floor" in norm)
                    and n >= 2
                    and "GF" in used
                ):
                    base = f"{n - 1}F"
                else:
                    base = f"{n}F"
            else:
                base = "GF" if (above_idx == 0 and "GF" not in used) else f"{max(1, above_idx)}F"
            above_idx += 1

        code = base
        suffix = 2
        while code in used:
            code = f"{base}_{suffix}"
            suffix += 1
        used.add(code)
        codes_by_id[int(st.id())] = code
        ordered_codes.append(code)

    return codes_by_id, ordered_codes


def _safe_union_polygons(polys: list[Polygon]) -> Polygon | None:
    if not polys:
        return None
    try:
        merged = unary_union(polys)
    except GEOSException:
        cleaned = [make_valid(set_precision(p, 5.0)) for p in polys]
        merged = unary_union(cleaned)
    if isinstance(merged, MultiPolygon):
        merged = max(merged.geoms, key=lambda g: g.area)
    if not isinstance(merged, Polygon) or merged.is_empty:
        return None
    if not merged.is_valid:
        merged = make_valid(merged)
        if isinstance(merged, MultiPolygon):
            merged = max(merged.geoms, key=lambda g: g.area)
    return merged if isinstance(merged, Polygon) and not merged.is_empty else None


def extract_ifc_mesh_footprint_mm(
    verts: Sequence[float],
    faces: Sequence[int],
) -> tuple[list[Point2D], float] | None:
    """Extract a true 2D XY floor footprint polygon (mm) & height from an IFC triangulated mesh."""
    n_verts = len(verts) // 3
    if n_verts < 3:
        return None

    # Vectorized (N, 3) mm vertex array: element-wise float64 ``* 1000.0`` is bit-identical to
    # the former per-vertex Python loop, as are the min/max and the triangle area expression.
    pts_np = np.asarray(verts[: 3 * n_verts], dtype=np.float64).reshape(n_verts, 3) * 1000.0
    pts3: list[tuple[float, float, float]] = [
        (float(x), float(y), float(z)) for x, y, z in pts_np.tolist()
    ]
    min_z, max_z = float(pts_np[:, 2].min()), float(pts_np[:, 2].max())
    height_mm = max(2400.0, round(max_z - min_z, 1))

    # 1. Project horizontal bottom triangles onto XY for exact L/T/polygonal footprints
    bottom_tris: list[Polygon] = []
    all_tris: list[Polygon] = []
    if faces and len(faces) >= 3:
        n_tri = len(faces) // 3
        idx = np.asarray(faces[: 3 * n_tri], dtype=np.int64).reshape(n_tri, 3)
        idx = idx[(idx < n_verts).all(axis=1)]
        pa, pb, pc = pts_np[idx[:, 0]], pts_np[idx[:, 1]], pts_np[idx[:, 2]]
        # Signed 2D triangle area * 2 (mm^2); ``~(a < 200)`` keeps NaN rows like the scalar path
        area2 = np.abs(
            (pb[:, 0] - pa[:, 0]) * (pc[:, 1] - pa[:, 1])
            - (pc[:, 0] - pa[:, 0]) * (pb[:, 1] - pa[:, 1])
        )
        keep = ~(area2 < 200.0)
        pa, pb, pc = pa[keep], pb[keep], pc[keep]
        if len(pa):
            rings = np.stack([pa[:, :2], pb[:, :2], pc[:, :2]], axis=1)
            tris = shapely.polygons(rings)
            valid = shapely.is_valid(tris)
            z_cut = min_z + 150.0
            is_bottom = (pa[:, 2] <= z_cut) & (pb[:, 2] <= z_cut) & (pc[:, 2] <= z_cut)
            for tri, ok, bot in zip(tris.tolist(), valid.tolist(), is_bottom.tolist(), strict=True):
                if not ok:
                    continue
                if bot:
                    bottom_tris.append(tri)
                if len(all_tris) < 240:
                    all_tris.append(tri)

    poly = _safe_union_polygons(bottom_tris)
    if poly is None or poly.area < 400_000.0:
        if all_tris and len(all_tris) <= 240:
            poly = _safe_union_polygons(all_tris)
        else:
            hull = MultiPoint([(p[0], p[1]) for p in pts3]).convex_hull
            poly = hull if isinstance(hull, Polygon) else None

    if poly is not None and poly.area >= 400_000.0:
        simp = poly.simplify(25.0, preserve_topology=True)
        if isinstance(simp, Polygon) and simp.is_valid and simp.area >= 400_000.0:
            poly = simp
        coords = list(poly.exterior.coords)[:-1]
        if len(coords) >= 3:
            pts_out = [Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in coords]
            return pts_out, height_mm

    # Fallback: AABB
    minx, maxx = float(pts_np[:, 0].min()), float(pts_np[:, 0].max())
    miny, maxy = float(pts_np[:, 1].min()), float(pts_np[:, 1].max())
    if (maxx - minx) * (maxy - miny) < 400_000.0:
        return None
    return (
        [
            Point2D(x_mm=round(minx, 2), y_mm=round(miny, 2)),
            Point2D(x_mm=round(maxx, 2), y_mm=round(miny, 2)),
            Point2D(x_mm=round(maxx, 2), y_mm=round(maxy, 2)),
            Point2D(x_mm=round(minx, 2), y_mm=round(maxy, 2)),
        ],
        height_mm,
    )


def find_ifc_sanitary_entities(ifc_file: Any) -> list[tuple[Any, str]]:
    """Locate sanitary fixtures across IFC4 (IfcSanitaryTerminal) & IFC2x3 (IfcFlowTerminal)."""
    found: list[tuple[Any, str]] = []
    seen: set[int] = set()
    for term in safe_ifc_by_type(ifc_file, "IfcSanitaryTerminal"):
        eid = int(term.id())
        seen.add(eid)
        hint = " ".join(
            str(getattr(term, attr, "") or "") for attr in ("PredefinedType", "ObjectType", "Name")
        ).strip()
        found.append((term, hint or "USERDEFINED"))

    # IFC2x3 lacks IfcSanitaryTerminal; sanitary fixtures appear as IfcFlowTerminal or
    # custom ArchiCAD/Revit IfcBuildingElementProxy objects.
    for term in safe_ifc_by_type(ifc_file, "IfcFlowTerminal", "IfcBuildingElementProxy"):
        eid = int(term.id())
        if eid in seen:
            continue
        hint = " ".join(
            str(getattr(term, attr, "") or "") for attr in ("PredefinedType", "ObjectType", "Name")
        ).strip()
        if _SANITARY_HINT_RE.search(hint):
            seen.add(eid)
            found.append((term, hint))
    return found


def extract_ifc_wall_segments_by_storey(
    ifc_file: Any,
    settings: Any,
    storey_codes_by_id: dict[int, str],
    *,
    max_walls: int = 1200,
) -> dict[str, list[tuple[Point2D, Point2D]]]:
    """Extract 2D wall centerline segments per storey when an IFC lacks IfcSpace entities."""
    import ifcopenshell.geom

    walls = safe_ifc_by_type(ifc_file, "IfcWallStandardCase", "IfcWall")
    by_storey: dict[str, list[tuple[Point2D, Point2D]]] = defaultdict(list)

    for wall in walls[:max_walls]:
        st = get_ifc_storey(wall)
        floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            shape: Any = ifcopenshell.geom.create_shape(settings, wall)
            geom = getattr(shape, "geometry", None)
            verts = getattr(geom, "verts", None) or ()
            if len(verts) < 9:
                continue
            xy = [
                (float(verts[i]) * 1000.0, float(verts[i + 1]) * 1000.0)
                for i in range(0, len(verts), 3)
            ]
            mrr = MultiPoint(xy).minimum_rotated_rectangle
            if not isinstance(mrr, Polygon):
                continue
            ring = list(mrr.exterior.coords)[:-1]
            if len(ring) != 4:
                continue
            e01 = math.hypot(ring[1][0] - ring[0][0], ring[1][1] - ring[0][1])
            e12 = math.hypot(ring[2][0] - ring[1][0], ring[2][1] - ring[1][1])
            if max(e01, e12) < 200.0:
                continue
            if e01 >= e12:
                a = ((ring[0][0] + ring[3][0]) * 0.5, (ring[0][1] + ring[3][1]) * 0.5)
                b = ((ring[1][0] + ring[2][0]) * 0.5, (ring[1][1] + ring[2][1]) * 0.5)
            else:
                a = ((ring[0][0] + ring[1][0]) * 0.5, (ring[0][1] + ring[1][1]) * 0.5)
                b = ((ring[2][0] + ring[3][0]) * 0.5, (ring[2][1] + ring[3][1]) * 0.5)
            by_storey[floor_code].append(
                (
                    Point2D(x_mm=round(a[0], 1), y_mm=round(a[1], 1)),
                    Point2D(x_mm=round(b[0], 1), y_mm=round(b[1], 1)),
                )
            )
        except Exception:
            _logger.debug("Skipping IFC wall with unreadable geometry during wall fallback.")
            continue
    return dict(by_storey)


def extract_ifc_element_pose_mm(elem: Any, to_mm: float) -> tuple[Point2D, float] | None:
    """Fast world-space 2D XY placement + local X-axis orientation (degrees) extraction."""
    placement = getattr(elem, "ObjectPlacement", None)
    if placement is None:
        return None
    try:
        import ifcopenshell.util.placement

        mat = ifcopenshell.util.placement.get_local_placement(placement)
        pt = Point2D(
            x_mm=round(float(mat[0][3]) * to_mm, 1),
            y_mm=round(float(mat[1][3]) * to_mm, 1),
        )
        ang = round(math.degrees(math.atan2(float(mat[1][0]), float(mat[0][0]))) % 360.0, 1)
        return pt, ang
    except Exception:
        rel = getattr(placement, "RelativePlacement", None)
        loc = getattr(rel, "Location", None)
        coords = getattr(loc, "Coordinates", None)
        if coords and len(coords) >= 2:
            pt = Point2D(
                x_mm=round(float(coords[0]) * to_mm, 1),
                y_mm=round(float(coords[1]) * to_mm, 1),
            )
            ref_dir = getattr(rel, "RefDirection", None)
            d_ratios = getattr(ref_dir, "DirectionRatios", None)
            ang = (
                round(math.degrees(math.atan2(float(d_ratios[1]), float(d_ratios[0]))) % 360.0, 1)
                if d_ratios and len(d_ratios) >= 2
                else 0.0
            )
            return pt, ang
    return None


def extract_ifc_element_xy_mm(elem: Any, to_mm: float) -> Point2D | None:
    """Fast world-space 2D XY placement extraction (microseconds, no 3D mesh required)."""
    pose = extract_ifc_element_pose_mm(elem, to_mm)
    return pose[0] if pose is not None else None


def _ifc_elem_label(elem: Any) -> str:
    return clean_utf8_text(
        " ".join(
            str(getattr(elem, attr, "") or "") for attr in ("Name", "ObjectType", "PredefinedType")
        )
    ).strip()


def extract_ifc_semantic_elements(
    ifc_file: Any,
    storey_codes_by_id: dict[int, str],
    to_mm: float,
) -> tuple[
    list[tuple[str, ArchitecturalSign]],
    list[tuple[str, Point2D, float, float]],
    list[tuple[str, Point2D, Point2D]],
]:
    """Extract architectural signs (furniture/stairs/lifts/sanitary), doors & windows from IFC."""
    signs: list[tuple[str, ArchitecturalSign]] = []
    doors: list[tuple[str, Point2D, float, float]] = []
    windows: list[tuple[str, Point2D, Point2D]] = []

    elem_to_floor: dict[int, str] = {}
    for rel in safe_ifc_by_type(ifc_file, "IfcRelContainedInSpatialStructure"):
        st = getattr(rel, "RelatingStructure", None)
        if st is None:
            continue
        fl_code = storey_codes_by_id.get(int(st.id()))
        if not fl_code:
            continue
        for rel_el in getattr(rel, "RelatedElements", ()) or ():
            elem_to_floor[int(rel_el.id())] = fl_code

    def _floor_for(elem: Any) -> str:
        eid = int(elem.id())
        if eid in elem_to_floor:
            return elem_to_floor[eid]
        st = get_ifc_storey(elem)
        return storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"

    # 1. Stairs & StairFlights -> STAIRWELL
    for st_ent in safe_ifc_by_type(ifc_file, "IfcStair", "IfcStairFlight")[:200]:
        pt = extract_ifc_element_xy_mm(st_ent, to_mm)
        if pt is None:
            continue
        signs.append(
            (
                _floor_for(st_ent),
                ArchitecturalSign(
                    sign_type="ifc_stair",
                    room_vote=RoomType.STAIRWELL,
                    weight=4.6,
                    centroid_mm=pt,
                    evidence=f"IFC {st_ent.is_a()} '{_ifc_elem_label(st_ent)[:36]}'",
                ),
            )
        )

    # 2. Transport elements (Elevators/Lifts) -> LIFT_SHAFT
    for tr_ent in safe_ifc_by_type(ifc_file, "IfcTransportElement")[:100]:
        pt = extract_ifc_element_xy_mm(tr_ent, to_mm)
        if pt is None:
            continue
        signs.append(
            (
                _floor_for(tr_ent),
                ArchitecturalSign(
                    sign_type="ifc_lift",
                    room_vote=RoomType.LIFT_SHAFT,
                    weight=4.8,
                    centroid_mm=pt,
                    evidence=f"IFC transport '{_ifc_elem_label(tr_ent)[:36]}'",
                ),
            )
        )

    # 3. Furnishing & FlowTerminal elements -> Desks, Beds, Sofas, Sanitary, Elevators, Kitchens
    for ent in safe_ifc_by_type(
        ifc_file,
        "IfcFurnishingElement",
        "IfcFurniture",
        "IfcFlowTerminal",
        "IfcSanitaryTerminal",
        "IfcBuildingElementProxy",
    )[:1200]:
        pt = extract_ifc_element_xy_mm(ent, to_mm)
        if pt is None:
            continue
        lbl = _ifc_elem_label(ent)
        if not lbl:
            continue
        s = classify_arch_block_or_element(lbl, pt)
        if s is not None:
            signs.append((_floor_for(ent), s))

    # 4. Doors (+ toilet partition doors as WC signs!) with real world-space rotation
    for d_ent in safe_ifc_by_type(ifc_file, "IfcDoor")[:800]:
        pose = extract_ifc_element_pose_mm(d_ent, to_mm)
        if pose is None:
            continue
        pt, ang_deg = pose
        fl = _floor_for(d_ent)
        raw_w = getattr(d_ent, "OverallWidth", None)
        w_mm = float(raw_w) * to_mm if isinstance(raw_w, (int, float)) and raw_w > 0 else 900.0
        w_mm = max(550.0, min(2400.0, w_mm))
        doors.append((fl, pt, round(w_mm, 1), ang_deg))
        lbl = _ifc_elem_label(d_ent)
        if lbl:
            s = classify_arch_block_or_element(lbl, pt)
            if s is not None and s.room_vote in (
                RoomType.WC,
                RoomType.LIFT_SHAFT,
                RoomType.WAREHOUSE,
            ):
                signs.append((fl, s))

    # 5. Windows (real OverallWidth & placement X-axis orientation)
    for w_ent in safe_ifc_by_type(ifc_file, "IfcWindow")[:800]:
        pose = extract_ifc_element_pose_mm(w_ent, to_mm)
        if pose is None:
            continue
        pt, ang_deg = pose
        raw_ww = getattr(w_ent, "OverallWidth", None)
        ww_mm = (
            float(raw_ww) * to_mm if isinstance(raw_ww, (int, float)) and raw_ww > 0 else 900.0
        )
        ww_mm = max(400.0, min(4500.0, ww_mm))
        rad = math.radians(ang_deg)
        half_dx = 0.5 * ww_mm * math.cos(rad)
        half_dy = 0.5 * ww_mm * math.sin(rad)
        w_start = Point2D(x_mm=round(pt.x_mm - half_dx, 1), y_mm=round(pt.y_mm - half_dy, 1))
        w_end = Point2D(x_mm=round(pt.x_mm + half_dx, 1), y_mm=round(pt.y_mm + half_dy, 1))
        windows.append((_floor_for(w_ent), w_start, w_end))

    return signs, doors, windows


def extract_ifc_stair_footprints_by_storey(
    ifc_file: Any,
    settings: Any,
    storey_codes_by_id: dict[int, str],
) -> dict[str, list[tuple[list[Point2D], float]]]:
    """Extract clustered 2D XY stairwell footprints per storey from BIM IfcStair/IfcStairFlight."""
    import ifcopenshell.geom

    elem_to_floor: dict[int, str] = {}
    for rel in safe_ifc_by_type(ifc_file, "IfcRelContainedInSpatialStructure"):
        st = getattr(rel, "RelatingStructure", None)
        if st is not None and st.is_a("IfcBuildingStorey"):
            fl = storey_codes_by_id.get(int(st.id()), "GF")
            for relem in getattr(rel, "RelatedElements", ()) or ():
                elem_to_floor[int(relem.id())] = fl

    # Map child flights/members back to their parent IfcStair's storey via IfcRelAggregates
    for rel in safe_ifc_by_type(ifc_file, "IfcRelAggregates"):
        parent = getattr(rel, "RelatingObject", None)
        if parent is not None and int(parent.id()) in elem_to_floor:
            pfl = elem_to_floor[int(parent.id())]
            for child in getattr(rel, "RelatedObjects", ()) or ():
                elem_to_floor.setdefault(int(child.id()), pfl)

    stair_ents: list[Any] = list(safe_ifc_by_type(ifc_file, "IfcStairFlight"))
    for st_ent in safe_ifc_by_type(ifc_file, "IfcStair"):
        if getattr(st_ent, "Representation", None) is not None:
            stair_ents.append(st_ent)
    if not stair_ents:
        return {}

    raw_by_storey: dict[str, list[tuple[Polygon, float]]] = defaultdict(list)
    for st_ent in stair_ents[:150]:
        floor_code = elem_to_floor.get(int(st_ent.id()))
        if floor_code is None:
            st = get_ifc_storey(st_ent)
            floor_code = storey_codes_by_id.get(int(st.id()), "GF") if st is not None else "GF"
        try:
            shape: Any = ifcopenshell.geom.create_shape(settings, st_ent)
            geom = getattr(shape, "geometry", None)
            verts = getattr(geom, "verts", None) or ()
            faces = getattr(geom, "faces", None) or ()
            fp = extract_ifc_mesh_footprint_mm(verts, faces)
            if fp is None:
                continue
            pts, h_mm = fp
            poly = Polygon([(p.x_mm, p.y_mm) for p in pts])
            if not poly.is_valid:
                poly = poly.buffer(0.0)
            if isinstance(poly, Polygon) and 1_200_000.0 <= poly.area <= 40_000_000.0:
                raw_by_storey[floor_code].append((poly, h_mm))
        except Exception:
            _logger.debug("Skipping IFC stair with unreadable mesh geometry.", exc_info=True)
            continue

    out: dict[str, list[tuple[list[Point2D], float]]] = {}
    for fl, items in raw_by_storey.items():
        # Cluster nearby flights (<= 1.2 m) belonging to the same stair core on this storey
        n = len(items)
        adj: dict[int, set[int]] = {i: set() for i in range(n)}
        for i in range(n):
            for j in range(i + 1, n):
                if items[i][0].distance(items[j][0]) <= 1200.0:
                    adj[i].add(j)
                    adj[j].add(i)
        seen: set[int] = set()
        merged_list: list[tuple[list[Point2D], float]] = []
        for i in range(n):
            if i in seen:
                continue
            stack = [i]
            comp: list[int] = []
            while stack:
                u = stack.pop()
                if u in seen:
                    continue
                seen.add(u)
                comp.append(u)
                stack.extend(adj[u] - seen)
            comb = unary_union([items[k][0] for k in comp])
            env = comb.minimum_rotated_rectangle if len(comp) >= 2 else items[comp[0]][0]
            if (
                isinstance(env, Polygon)
                and env.is_valid
                and 1_500_000.0 <= env.area <= 38_000_000.0
            ):
                ring = list(env.exterior.coords)[:-1]
                if len(ring) >= 3:
                    pts_out = [
                        Point2D(x_mm=round(float(x), 1), y_mm=round(float(y), 1)) for x, y in ring
                    ]
                    avg_h = max(2400.0, min(5000.0, sum(items[k][1] for k in comp) / len(comp)))
                    merged_list.append((pts_out, avg_h))
        if merged_list:
            out[fl] = merged_list
    return out
