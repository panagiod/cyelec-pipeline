"""PDF preflight inspection, multi-page vector floor extraction & scanned-blueprint DXF builder."""

from __future__ import annotations

import io
import math
import re
from pathlib import Path
from typing import Any, Literal

import pypdfium2 as pdfium
from pydantic import BaseModel, ConfigDict, Field, field_validator
from shapely.geometry import Point as ShapelyPoint
from shapely.geometry import Polygon

from cyelec.ingest.pdf_pdfium_extract import (
    PDFIUM_LOCK,
    inspect_pdfium_page,
    render_pdfium_page_jpeg_data_url,
)
from cyelec.ingest.pdf_vector_ingest import (
    _detect_pdf_scale,
    ingest_vector_pdf,
)
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DoorOpening,
    PlumbingFixture,
    Point2D,
    Room,
    RoomType,
    WallSegment,
)
from cyelec.render.building_dxf import render_building_to_dxf
from cyelec.standards_loader import load_standards, normalize_label

_SAFE_FLOOR_RE = re.compile(r"[^A-Z0-9_-]")
_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9_-]")

_FLOOR_ROOM_WORD_HINTS = (
    "bedroom",
    "kitchen",
    "living",
    "lounge",
    "bathroom",
    "office",
    "wc",
    "dining",
    "corridor",
    "hall",
    "veranda",
    "majlis",
    "family",
    "σαλονι",
    "καθιστικ",
    "τραπεζαρ",
    "κουζιν",
    "υπνοδωματ",
    "μπανι",
    "βεραντ",
    "αποθηκ",
    "πλυσταρ",
    "kuche",
    "flur",
    "buro",
    "schlaf",
)

_NON_ARCH_SHEET_TOKENS = (
    "αποχετευσ",
    "υδρευσ",
    "drainage",
    "plumbing",
    "small power",
    "power-electrical",
    "lighting-electrical",
    "ligting-electrical",
    "electrical layout",
    "electrical plan",
    "t.v. & telephone",
    "distribution board",
    "db-ground",
    "db-first",
    "conduit pipe",
    "ηλεκτρολογικ",
    "διακοπτησ απλοσ",
    "διακοπτησ αλε-ρετουρ",
    "ρευματοδοτησ",
    "φωτιστικο οροφησ",
    "συρματωσεισ",
)

_DETAIL_SCHEDULE_TOKENS = (
    "finishing schedule",
    "room finishes schedule",
    "schedule of doors",
    "schedule of windows",
    "schedules , details",
    "door, window & ironmongery",
    "miscellaneous details",
    "τυπικη τομη",
    "typical section",
    "typical detail",
    "plan of kitchen",
)

_EXPLICIT_ELEV_SECTION_TOKENS = (
    "right side elevation",
    "left side elevation",
    "front elevation",
    "rear elevation",
    "back elevation",
    "side elevation",
    "north elevation",
    "south elevation",
    "east elevation",
    "west elevation",
    "sections and",
)

_FLOOR_LEVEL_DATUM_RE = re.compile(
    r"\b(?:ground|first|second|third|fourth|roof|finished|structural)\s+floor\s+level\b"
)


class PdfPagePreflight(BaseModel):
    """Per-page structural inspection summary + lightweight preview thumbnail."""

    model_config = ConfigDict(extra="forbid")

    page_no: int = Field(ge=1)
    width_pt: float
    height_pt: float
    vector_segments: int = Field(ge=0)
    text_words: int = Field(ge=0)
    is_vector: bool
    detected_scale: int | None = None
    title_hint: str = ""
    suggested_role: Literal["floor_plan", "site_plan", "elevation_section", "unknown"] = "unknown"
    suggested_floor: str = "GF"
    thumbnail_data_url: str = ""


class PdfPreflightResult(BaseModel):
    """Document-level PDF classification for instant UI preflight & floor-page routing."""

    model_config = ConfigDict(extra="forbid")

    filename: str
    page_count: int = Field(ge=1)
    inspected_pages: int = Field(ge=1)
    classification: Literal["vector_single", "vector_multipage", "scanned_raster"]
    vector_floor_pages: list[int] = Field(default_factory=list)
    scanned_floor_pages: list[int] = Field(default_factory=list)
    ocr_available: bool = False
    pages: list[PdfPagePreflight] = Field(default_factory=list)
    recommended_action: str = ""


class TracedRoomSpec(BaseModel):
    """Single room traced over a calibrated scanned blueprint in the browser."""

    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=120)
    room_type: RoomType
    polygon_mm: list[tuple[float, float]] = Field(min_length=3, max_length=64)

    @field_validator("polygon_mm")
    @classmethod
    def _validate_finite_polygon(cls, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        for x, y in pts:
            if not (math.isfinite(x) and math.isfinite(y)):
                raise ValueError("Room polygon coordinates must be finite numbers.")
            if abs(x) > 500_000.0 or abs(y) > 500_000.0:
                raise ValueError("Room polygon coordinates exceed 500 m limit.")
        return pts


class TracedFloorSpec(BaseModel):
    """One calibrated floor plan traced from a scanned PDF or image blueprint."""

    model_config = ConfigDict(extra="forbid")

    floor: str = Field(default="GF", min_length=1, max_length=16)
    submain_m: float = Field(default=10.0, ge=1.0, le=200.0)
    ceiling_height_mm: float = Field(default=3000.0, ge=2100.0, le=8000.0)
    db_location_mm: tuple[float, float] | None = None
    doors_mm: list[tuple[float, float]] = Field(default_factory=list, max_length=60)
    rooms: list[TracedRoomSpec] = Field(min_length=1, max_length=60)


class ExportedFloorDxf(BaseModel):
    """Generated standard AutoCAD R2018 .dxf file payload for one floor."""

    model_config = ConfigDict(extra="forbid")

    floor: str
    filename: str
    submain_m: float
    room_count: int
    total_area_m2: float
    dxf_text: str


def _classify_page_role(
    words: list[dict[str, Any]], page_no: int
) -> tuple[str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str]:
    joined = " ".join(str(w.get("text", "")) for w in words[:1600])
    norm = normalize_label(joined)
    room_hint_cnt = sum(1 for tok in _FLOOR_ROOM_WORD_HINTS if tok in norm)
    has_plan_with_rooms = (
        ("floor plan" in norm and "floor plans" not in norm)
        or "κατοψη" in norm
        or "ground floor plan" in norm
    ) and room_hint_cnt >= 3

    # 1. Reject MEP / electrical / drainage / schedule / detail / exam-exercise sheets first
    if any(k in norm for k in _NON_ARCH_SHEET_TOKENS):
        return f"Page {page_no} (MEP / Drainage / Electrical)", "unknown", f"F{page_no}"
    if any(k in norm for k in _DETAIL_SCHEDULE_TOKENS) and not has_plan_with_rooms:
        return f"Page {page_no} (Detail / Schedule)", "elevation_section", f"F{page_no}"
    if any(k in norm for k in ("ασκηση", "φυλλο σχεδιασησ", "μοναδεσ")) and room_hint_cnt < 3:
        if any(k in norm for k in ("τομη", "προσοψη", "οψη", "σκαλασ")):
            return f"Page {page_no} (Elevation / Section)", "elevation_section", f"F{page_no}"
        return f"Page {page_no} (Exam / Notes)", "unknown", f"F{page_no}"
    if any(
        k in norm
        for k in (
            "roof plan",
            "roof floor plan",
            "roof garden",
            "roof layout",
            "κατοψη δωματ",
            "κατοψη στεγ",
        )
    ):
        return f"Page {page_no} (Roof Plan)", "elevation_section", "RF"

    if any(k in norm for k in _EXPLICIT_ELEV_SECTION_TOKENS) and not has_plan_with_rooms:
        return f"Page {page_no} (Elevation / Section)", "elevation_section", f"F{page_no}"

    # Strip section/elevation datum strings ("FIRST FLOOR LEVEL") before matching floor titles
    norm_titles = _FLOOR_LEVEL_DATUM_RE.sub(" ", norm)

    # 2. Check explicit floor-level titles BEFORE incidental elevation/section callout references
    if any(k in norm_titles for k in ("basement", "υπογει", "keller")):
        return f"Page {page_no} (Basement B1)", "floor_plan", "B1"
    if any(k in norm_titles for k in ("ground floor", "ισογει", "erdgeschoss", "rez de chaussee")):
        return f"Page {page_no} (Ground Floor GF)", "floor_plan", "GF"
    if any(
        k in norm_titles
        for k in ("first floor", "1st floor", "α οροφ", "πρωτ", "1 og", "1er etage")
    ):
        return f"Page {page_no} (First Floor 1F)", "floor_plan", "1F"
    if any(k in norm_titles for k in ("second floor", "2nd floor", "β οροφ", "δευτερ", "2 og")):
        return f"Page {page_no} (Second Floor 2F)", "floor_plan", "2F"
    if any(k in norm_titles for k in ("third floor", "3rd floor", "γ οροφ", "3 og")):
        return f"Page {page_no} (Third Floor 3F)", "floor_plan", "3F"
    if (
        ("floor plan" in norm_titles and "floor plans" not in norm_titles)
        or "κατοψη" in norm_titles
        or room_hint_cnt >= 3
    ):
        return f"Page {page_no} (Floor Plan)", "floor_plan", "GF" if page_no == 1 else f"{page_no}F"
    if any(k in norm_titles for k in ("elevation", "section", "οψη", "προσοψη", "τομη")):
        return f"Page {page_no} (Elevation / Section)", "elevation_section", f"F{page_no}"
    if any(k in norm_titles for k in ("site plan", "general plan", "χωροταξικ", "τοπογραφικ")):
        return f"Page {page_no} (Site / General Plan)", "site_plan", "SITE"
    if any(k in norm_titles for k in ("roof", "δωμα", "στεγ")):
        return f"Page {page_no} (Roof Plan)", "elevation_section", "RF"
    if room_hint_cnt >= 1 and len(words) <= 120:
        return f"Page {page_no} (Floor Plan)", "floor_plan", "GF" if page_no == 1 else f"{page_no}F"
    return f"Page {page_no}", "unknown", "GF" if page_no == 1 else f"F{page_no}"


def inspect_pdf_document(
    pdf_path: Path,
    *,
    filename: str | None = None,
    max_pages: int = 20,
    thumb_width_px: int = 320,
) -> PdfPreflightResult:
    """Inspect an uploaded PDF via C++ PDFium to separate vector CAD exports from scanned scans."""
    pages_out: list[PdfPagePreflight] = []
    explicit_floor_vec_pages: list[int] = []
    fallback_unknown_vec_pages: list[int] = []

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            total_pages = len(doc)
            if total_pages == 0:
                raise ValueError("Uploaded PDF contains zero pages.")
            limit = min(total_pages, max_pages)
            for idx in range(limit):
                pno = idx + 1
                pg = doc[idx]
                try:
                    stats = inspect_pdfium_page(pg)
                    words = stats.text_words
                    title_hint, role, floor_lbl = _classify_page_role(words, pno)
                    is_raster_wrapped = (
                        stats.max_image_coverage >= 0.40 and stats.segment_count < 250
                    )
                    is_marketing_text = (
                        stats.segment_count < 120 and role == "unknown" and len(words) >= 80
                    )
                    is_vec = (
                        stats.segment_count >= 25
                        and not is_raster_wrapped
                        and not is_marketing_text
                    )
                    scale_n, scale_found = _detect_pdf_scale(words) if words else (100, False)
                    if is_vec and role == "floor_plan":
                        explicit_floor_vec_pages.append(pno)
                    elif is_vec and role == "unknown":
                        fallback_unknown_vec_pages.append(pno)
                    thumb_url, _, _ = render_pdfium_page_jpeg_data_url(
                        pg, max_width_px=thumb_width_px, quality=68
                    )
                finally:
                    pg.close()
                pages_out.append(
                    PdfPagePreflight(
                        page_no=pno,
                        width_pt=round(stats.width_pt, 1),
                        height_pt=round(stats.height_pt, 1),
                        vector_segments=stats.segment_count,
                        text_words=len(words),
                        is_vector=is_vec,
                        detected_scale=scale_n if scale_found else None,
                        title_hint=title_hint,
                        suggested_role=role,
                        suggested_floor=floor_lbl,
                        thumbnail_data_url=thumb_url,
                    )
                )
        finally:
            doc.close()

    has_raster_pages = any(not p.is_vector for p in pages_out)
    has_raster_floor_pages = any(
        (not p.is_vector) and p.suggested_role == "floor_plan" for p in pages_out
    )
    if has_raster_pages and not explicit_floor_vec_pages:
        # Ignore sparse decorative brochure vector pages (<120 segs) when raster pages exist
        fallback_unknown_vec_pages = [
            p.page_no
            for p in pages_out
            if p.page_no in fallback_unknown_vec_pages and p.vector_segments >= 120
        ]
    vector_pages = explicit_floor_vec_pages or fallback_unknown_vec_pages

    # Normalize single-floor vector sheet default code ("2F" -> "GF" when title was generic)
    if len(vector_pages) == 1:
        sole_pno = vector_pages[0]
        pages_out = [
            p.model_copy(update={"suggested_floor": "GF"})
            if p.page_no == sole_pno
            and p.title_hint == f"Page {sole_pno} (Floor Plan)"
            and p.suggested_floor == f"{sole_pno}F"
            else p
            for p in pages_out
        ]

    from cyelec.ingest.ocr_blueprint import is_ocr_available, ocr_classify_scanned_pages

    ocr_ok = is_ocr_available()
    scanned_floor_pages: list[int] = []
    any_vector = bool(vector_pages) and not (
        has_raster_floor_pages and not explicit_floor_vec_pages
    )
    if not any_vector:
        classification: Literal["vector_single", "vector_multipage", "scanned_raster"] = (
            "scanned_raster"
        )
        if ocr_ok:
            ocr_titles = ocr_classify_scanned_pages(pdf_path, total_pages, max_pages=max_pages)
            enriched: list[PdfPagePreflight] = []
            for p in pages_out:
                updated_page = p
                if p.page_no in ocr_titles:
                    hint, role, fl_lbl, det_sc = ocr_titles[p.page_no]
                    updated_page = p.model_copy(
                        update={
                            "title_hint": hint,
                            "suggested_role": role,
                            "suggested_floor": fl_lbl,
                            "detected_scale": det_sc or p.detected_scale,
                        }
                    )
                if updated_page.suggested_role == "floor_plan":
                    scanned_floor_pages.append(updated_page.page_no)
                enriched.append(updated_page)
            pages_out = enriched
            order_rank = {"B2": 0, "B1": 1, "GF": 2, "1F": 3, "2F": 4, "3F": 5}
            fl_by_pno = {p.page_no: p.suggested_floor for p in pages_out}
            scanned_floor_pages.sort(key=lambda pn: (order_rank.get(fl_by_pno.get(pn, ""), 9), pn))
        else:
            scanned_floor_pages = [p.page_no for p in pages_out if p.suggested_role == "floor_plan"]
        action = f"Scanned architectural PDF ({total_pages} pages, 0 CAD vectors). " + (
            f"OCR detected {len(scanned_floor_pages)} floor plan page(s) — "
            "open Blueprint Review to auto-detect rooms & solve."
            if scanned_floor_pages
            else "Open Blueprint Review to auto-detect or trace rooms & solve."
        )
    elif len(vector_pages) >= 2:
        classification = "vector_multipage"
        action = (
            f"Multi-page vector CAD PDF detected ({len(vector_pages)} floor-plan pages). "
            "Select the floor pages below to extract and solve as a multi-floor building."
        )
    else:
        classification = "vector_single"
        action = "CAD-exported vector PDF ready for direct BS 7671 & EAC solve."

    return PdfPreflightResult(
        filename=filename or pdf_path.name,
        page_count=total_pages,
        inspected_pages=len(pages_out),
        classification=classification,
        vector_floor_pages=vector_pages,
        scanned_floor_pages=scanned_floor_pages,
        ocr_available=ocr_ok,
        pages=pages_out,
        recommended_action=action,
    )


def render_pdf_page_image(
    pdf_path: Path,
    page_no: int,
    *,
    max_width_px: int = 1800,
) -> tuple[str, int, int]:
    """Render one specific 1-indexed PDF page at high resolution via C++ PDFium."""
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_no < 1 or page_no > len(doc):
                raise ValueError(f"Requested page {page_no} out of range (1..{len(doc)}).")
            pg = doc[page_no - 1]
            try:
                return render_pdfium_page_jpeg_data_url(pg, max_width_px=max_width_px, quality=82)
            finally:
                pg.close()
        finally:
            doc.close()


def _model_to_dxf_text(model: BuildingModel) -> str:
    doc = render_building_to_dxf(model)
    buf = io.StringIO()
    doc.write(buf)
    return buf.getvalue()


def extract_vector_pdf_floors_to_dxf(
    pdf_path: Path,
    page_specs: list[tuple[int, str, float]],
    *,
    project_name: str = "Vector PDF Multi-Floor",
) -> list[ExportedFloorDxf]:
    """Extract selected pages from a multi-page vector PDF into clean layered floor DXF files."""
    if not page_specs:
        raise ValueError("Select at least one vector PDF floor page to extract.")
    std = load_standards()
    safe_proj = project_name.strip()[:160] or "Vector PDF Multi-Floor"
    stem = _SAFE_STEM_RE.sub("_", safe_proj).strip("_")[:32] or "FloorPlan"
    out: list[ExportedFloorDxf] = []
    first_err: ValueError | None = None
    for idx, (page_no, floor_raw, submain_m) in enumerate(page_specs):
        floor = _SAFE_FLOOR_RE.sub("", floor_raw.upper())[:12] or f"F{idx + 1}"
        try:
            model, _flags = ingest_vector_pdf(
                pdf_path,
                standards=std,
                project_name=f"{safe_proj} ({floor})"[:200],
                page_index=page_no - 1,
            )
        except ValueError as exc:
            if len(page_specs) == 1:
                raise
            if first_err is None:
                first_err = exc
            continue
        updated_rooms = [r.model_copy(update={"floor": floor}) for r in model.rooms]
        model_floor = model.model_copy(
            update={
                "rooms": updated_rooms,
                "db_anchor": model.db_anchor.model_copy(update={"id": f"DB-{floor}"}),
            }
        )
        dxf_text = _model_to_dxf_text(model_floor)
        out.append(
            ExportedFloorDxf(
                floor=floor,
                filename=f"{stem}_{floor}.dxf",
                submain_m=round(max(1.0, float(submain_m)), 1),
                room_count=len(updated_rooms),
                total_area_m2=round(sum(r.area_m2 for r in updated_rooms), 2),
                dxf_text=dxf_text,
            )
        )
    if not out and first_err is not None:
        raise first_err
    return out


def _deduplicated_walls(rooms: list[Room]) -> list[WallSegment]:
    seen: set[tuple[int, int, int, int]] = set()
    walls: list[WallSegment] = []
    for r in rooms:
        pts = r.polygon_mm
        for i in range(len(pts)):
            p1, p2 = pts[i], pts[(i + 1) % len(pts)]
            if math.hypot(p2.x_mm - p1.x_mm, p2.y_mm - p1.y_mm) < 150.0:
                continue
            k1 = (
                round(p1.x_mm / 50),
                round(p1.y_mm / 50),
                round(p2.x_mm / 50),
                round(p2.y_mm / 50),
            )
            k2 = (k1[2], k1[3], k1[0], k1[1])
            key = min(k1, k2)
            if key in seen:
                continue
            seen.add(key)
            walls.append(
                WallSegment(
                    id=f"W{len(walls) + 1}",
                    start=p1,
                    end=p2,
                    thickness_mm=220.0,
                    is_exterior=False,
                )
            )
    return walls


def build_dxf_from_traced_floors(
    floors: list[TracedFloorSpec],
    *,
    project_name: str = "Traced Blueprint Project",
    building_type: BuildingType = BuildingType.INDEPENDENT_HOUSE,
) -> list[ExportedFloorDxf]:
    """Convert calibrated browser-traced floor rooms into standard layered AutoCAD R2018 DXFs."""
    std = load_standards()
    stem = _SAFE_STEM_RE.sub("_", project_name).strip("_")[:32] or "TracedPlan"
    out: list[ExportedFloorDxf] = []

    for f_idx, fl in enumerate(floors):
        floor = _SAFE_FLOOR_RE.sub("", fl.floor.upper())[:12] or f"F{f_idx + 1}"
        # Shift coordinates to non-negative origin for clean CAD layout
        all_xs = [x for rm in fl.rooms for x, _ in rm.polygon_mm]
        all_ys = [y for rm in fl.rooms for _, y in rm.polygon_mm]
        min_x, min_y = min(all_xs), min(all_ys)

        rooms: list[Room] = []
        room_polys: list[Polygon] = []
        for r_idx, rm in enumerate(fl.rooms, 1):
            shifted = [(round(x - min_x, 1), round(y - min_y, 1)) for x, y in rm.polygon_mm]
            poly_raw = Polygon(shifted)
            if not poly_raw.is_valid:
                poly_raw = poly_raw.buffer(0)
            if poly_raw.geom_type == "MultiPolygon":
                poly = max(poly_raw.geoms, key=lambda g: g.area)
            elif poly_raw.geom_type == "Polygon":
                poly = poly_raw
            else:
                continue
            area_m2 = round(float(poly.area) / 1_000_000.0, 2)
            if area_m2 < 1.0:
                continue
            clean_coords = [
                (round(float(x), 1), round(float(y), 1)) for x, y in list(poly.exterior.coords)[:-1]
            ]
            if len(clean_coords) < 3:
                continue
            pts_mm = [Point2D(x_mm=x, y_mm=y) for x, y in clean_coords]
            rt = std.room_templates.rooms[rm.room_type]
            fixtures: list[PlumbingFixture] = []
            if rm.room_type in (RoomType.BATHROOM, RoomType.ENSUITE):
                bx0, by0, bx1, by1 = poly.bounds
                fw = min(900.0, max(500.0, (bx1 - bx0) * 0.35))
                fh = min(1400.0, max(600.0, (by1 - by0) * 0.40))
                fixtures.append(
                    PlumbingFixture(
                        id=f"{floor}-FIX{r_idx}",
                        room_id=f"{floor}_R{r_idx}",
                        fixture_type="shower_tray",
                        polygon_mm=[
                            Point2D(x_mm=round(bx1 - fw, 1), y_mm=round(by1 - fh, 1)),
                            Point2D(x_mm=round(bx1, 1), y_mm=round(by1 - fh, 1)),
                            Point2D(x_mm=round(bx1, 1), y_mm=round(by1, 1)),
                            Point2D(x_mm=round(bx1 - fw, 1), y_mm=round(by1, 1)),
                        ],
                    )
                )
            rooms.append(
                Room(
                    id=f"{floor}_R{r_idx}",
                    raw_label=rm.label.strip(),
                    normalized_type=rm.room_type,
                    floor=floor,
                    polygon_mm=pts_mm,
                    area_m2=area_m2,
                    ceiling_height_mm=fl.ceiling_height_mm,
                    is_wet_room=rt.is_wet_room,
                    is_outdoor=rt.is_outdoor,
                    ambient_temp_c=(
                        std.eac_rules.ambient_defaults_c.roof_outdoor_c if rt.is_outdoor else None
                    ),
                    fixtures=fixtures,
                )
            )
            room_polys.append(poly)
        if not rooms:
            raise ValueError(f"Floor {floor} has no valid traced rooms (>= 1.0 m²).")

        doors: list[DoorOpening] = []
        for d_idx, (dx, dy) in enumerate(fl.doors_mm, 1):
            sx, sy = round(dx - min_x, 1), round(dy - min_y, 1)
            dpt = ShapelyPoint(sx, sy)
            best_i = min(
                range(len(room_polys)),
                key=lambda i: float(room_polys[i].exterior.distance(dpt)),
            )
            if float(room_polys[best_i].exterior.distance(dpt)) <= 1200.0:
                doors.append(
                    DoorOpening(
                        id=f"{floor}-D{d_idx}",
                        room_id=rooms[best_i].id,
                        hinge=Point2D(x_mm=sx, y_mm=sy),
                        width_mm=900.0,
                        angle_deg=0.0,
                        swing_dir="ccw",
                    )
                )

        if fl.db_location_mm is not None:
            db_pt = Point2D(
                x_mm=round(fl.db_location_mm[0] - min_x, 1),
                y_mm=round(fl.db_location_mm[1] - min_y, 1),
            )
        else:
            corr = next((r for r in rooms if r.normalized_type == RoomType.CORRIDOR), None)
            db_pt = (corr or max(rooms, key=lambda r: r.area_m2)).centroid_mm()

        model = BuildingModel(
            project_name=f"{project_name} ({floor})",
            building_type=building_type,
            total_floor_area_m2=round(sum(r.area_m2 for r in rooms), 2),
            rooms=rooms,
            walls=_deduplicated_walls(rooms),
            doors=doors,
            db_anchor=DistributionBoardAnchor(id=f"DB-{floor}", location_mm=db_pt),
        )
        out.append(
            ExportedFloorDxf(
                floor=floor,
                filename=f"{stem}_{floor}.dxf",
                submain_m=fl.submain_m,
                room_count=len(rooms),
                total_area_m2=model.total_floor_area_m2,
                dxf_text=_model_to_dxf_text(model),
            )
        )
    return out
