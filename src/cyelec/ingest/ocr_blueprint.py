"""Bilingual (EN+EL) OCR & wall-aware room auto-detector for scanned architectural PDFs.

Uses the isolated Apache-2.0 ``tesseract`` CLI (via ``subprocess.run(..., shell=False)``) combined
with NumPy/SciPy morphological wall masking to:
  1. Classify scanned blueprint pages (Floor Plans B1/GF/1F vs. Site Plan / Elevations / Sections).
  2. Detect printed room labels (EN & EL) via deterministic ``classify_room_label``.
  3. Estimate room bounding boxes against thick architectural wall bands for engineer review.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field
from scipy import ndimage

from cyelec.ingest.room_classifier import classify_room_label
from cyelec.models.building import RoomType
from cyelec.standards_loader import load_standards, normalize_label

_SCALE_RE = re.compile(r"\b1\s*[:/]\s*(50|75|100|125|150|200|250)\b")
_NON_ROOM_TOKENS = frozenset(
    {
        "open",
        "down",
        "up",
        "ventilation",
        "section",
        "elevation",
        "plan",
        "floor",
        "ground",
        "first",
        "second",
        "basement",
        "roof",
        "scale",
        "north",
        "south",
        "east",
        "west",
        "fence",
        "wall",
        "green",
        "drainage",
        "general",
    }
)

# Typical room half-extents (m) used to bound ray-cast estimates on open-plan / noisy scans
_ROOM_DIM_BOUNDS_M: dict[RoomType, tuple[float, float, float, float]] = {
    # room_type: (min_w, max_w, min_h, max_h)
    RoomType.WC: (1.4, 3.2, 1.4, 3.2),
    RoomType.BATHROOM: (1.8, 4.2, 1.8, 4.2),
    RoomType.ENSUITE: (1.8, 4.0, 1.8, 4.0),
    RoomType.LIFT_SHAFT: (1.4, 2.4, 1.4, 2.4),
    RoomType.STAIRWELL: (2.2, 5.5, 2.2, 5.5),
    RoomType.CORRIDOR: (1.6, 6.5, 1.6, 5.0),
    RoomType.UTILITY: (2.0, 5.0, 1.8, 4.5),
    RoomType.STORAGE: (2.0, 6.5, 1.8, 5.5),
    RoomType.PLANT_ROOM: (2.5, 6.5, 2.2, 5.5),
    RoomType.KITCHEN: (3.0, 6.5, 2.8, 6.0),
    RoomType.LIVING_ROOM: (3.8, 8.5, 3.4, 7.5),
    RoomType.KITCHEN_LIVING: (4.2, 9.5, 3.6, 8.0),
    RoomType.MASTER_BEDROOM: (3.4, 6.5, 3.2, 6.0),
    RoomType.BEDROOM: (3.0, 5.5, 2.8, 5.2),
    RoomType.VERANDA: (2.2, 8.0, 2.0, 6.0),
}
_DEFAULT_BOUNDS_M = (2.4, 6.0, 2.2, 5.5)


class AutoDetectedRoom(BaseModel):
    """Single room pre-detected on a scanned architectural blueprint page (canvas pixel coords)."""

    model_config = ConfigDict(extra="forbid")

    label: str
    room_type: RoomType
    x0_px: float
    y0_px: float
    x1_px: float
    y1_px: float
    area_m2: float = Field(ge=0.5)
    confidence: float = Field(ge=0.0, le=1.0)


class AutoDetectedFloor(BaseModel):
    """Auto-detected floor plan metadata, calibration & candidate room boxes for review."""

    model_config = ConfigDict(extra="forbid")

    page_no: int = Field(ge=1)
    floor: str
    title_hint: str
    submain_m: float = Field(ge=1.0, le=200.0)
    detected_scale: int = Field(default=100, ge=20, le=500)
    mm_per_px: float = Field(gt=0.0)
    image_width_px: int = Field(ge=1)
    image_height_px: int = Field(ge=1)
    db_px: tuple[float, float] | None = None
    rooms: list[AutoDetectedRoom] = Field(default_factory=list)


class AutoDetectedBlueprintResponse(BaseModel):
    """Full multi-floor auto-detection output for a scanned architectural PDF."""

    model_config = ConfigDict(extra="forbid")

    ocr_available: bool
    detected_floors: list[AutoDetectedFloor] = Field(default_factory=list)
    summary: str = ""


def _tesseract_bin() -> str | None:
    return shutil.which("tesseract")


def is_ocr_available() -> bool:
    """Return True if the isolated Tesseract OCR binary is installed on PATH."""
    return _tesseract_bin() is not None


def _run_tesseract(
    image_path: Path,
    *,
    psm: str = "11",
    tsv: bool = False,
    langs: str = "eng+ell",
) -> str:
    exe = _tesseract_bin()
    if exe is None:
        return ""
    cmd = [exe, str(image_path), "stdout", "-l", langs, "--psm", psm]
    if tsv:
        cmd.append("tsv")
    env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            env=env,
            timeout=25,
            check=False,
        )
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def classify_ocr_title_text(
    text: str, page_no: int
) -> tuple[
    str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None
]:
    """Classify a scanned blueprint page title string into role, floor code & detected scale."""
    norm = normalize_label(text)
    scale_match = _SCALE_RE.search(text)
    det_scale = int(scale_match.group(1)) if scale_match else None

    if re.search(
        r"(?:^|\b)(?:elevation|eleyation|eleyalioun|section|οψη|οψεις|προσοψη|τομη|τομες)(?:\b|$)",
        norm,
    ):
        return (
            f"Page {page_no} (Elevation / Section)",
            "elevation_section",
            f"F{page_no}",
            det_scale,
        )
    if any(k in norm for k in ("roof", "drainage", "δωμα", "στεγ")):
        return f"Page {page_no} (Roof Plan)", "elevation_section", "RF", det_scale
    if any(
        k in norm for k in ("site plan", "general plan", "χωροταξικ", "τοπογραφικ", "scale 1200")
    ):
        return f"Page {page_no} (Site / General Plan)", "site_plan", "SITE", det_scale
    if any(k in norm for k in ("basement", "υπογει")):
        return f"Page {page_no} (Basement B1)", "floor_plan", "B1", det_scale or 100
    if any(k in norm for k in ("ground floor", "ισογει")):
        return f"Page {page_no} (Ground Floor GF)", "floor_plan", "GF", det_scale or 100
    if any(k in norm for k in ("first floor", "1st floor", "α οροφ", "πρωτ")):
        return f"Page {page_no} (First Floor 1F)", "floor_plan", "1F", det_scale or 100
    if any(k in norm for k in ("second floor", "2nd floor", "β οροφ", "δευτερ")):
        return f"Page {page_no} (Second Floor 2F)", "floor_plan", "2F", det_scale or 100
    if any(k in norm for k in ("floor plan", "κατοψη")):
        return (
            f"Page {page_no} (Floor Plan)",
            "floor_plan",
            "GF" if page_no == 1 else f"{page_no}F",
            det_scale or 100,
        )
    return f"Page {page_no}", "unknown", "GF" if page_no == 1 else f"F{page_no}", det_scale


def ocr_classify_scanned_pages(
    pdf_path: Path, page_count: int, *, max_pages: int = 20
) -> dict[
    int,
    tuple[str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None],
]:
    """Run fast parallel bottom-band title OCR across scanned PDF pages."""
    if not is_ocr_available():
        return {}
    import pypdfium2 as pdfium

    limit = min(page_count, max_pages)
    results: dict[
        int,
        tuple[
            str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None
        ],
    ] = {}
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        with tempfile.TemporaryDirectory(prefix="cyelec_ocr_titles_") as td:
            tasks: list[tuple[int, Path]] = []
            for idx in range(limit):
                pg = doc[idx]
                w_pt, _ = pg.get_size()
                scale = min(1.4, 1400.0 / max(float(w_pt), 1.0))
                img = pg.render(scale=scale).to_pil().convert("L")
                w, h = img.size
                band = ImageOps.autocontrast(
                    img.crop((0, int(h * 0.78), int(w * 0.58), int(h * 0.96)))
                )
                bp = Path(td) / f"title_{idx + 1}.png"
                band.save(bp)
                tasks.append((idx + 1, bp))

            def _worker(item: tuple[int, Path]) -> tuple[int, str]:
                return item[0], _run_tesseract(item[1], psm="11", tsv=False)

            with ThreadPoolExecutor(max_workers=min(4, max(1, len(tasks)))) as pool:
                for pno, raw_txt in pool.map(_worker, tasks):
                    results[pno] = classify_ocr_title_text(raw_txt, pno)
    finally:
        doc.close()
    return results


def _build_wall_mask(gray_img: Image.Image) -> np.ndarray:
    """Build binary mask of thick architectural walls (filtering thin hatch/dim lines)."""
    arr = np.asarray(gray_img, dtype=np.uint8)
    # Dark strokes (ink pixels < 175)
    dark = arr < 175
    # Architectural walls are thicker than thin dimension/furniture strokes (>= 3px)
    thick_h = ndimage.binary_opening(dark, structure=np.ones((2, 9), dtype=bool))
    thick_v = ndimage.binary_opening(dark, structure=np.ones((9, 2), dtype=bool))
    walls = thick_h | thick_v
    # Close tiny scan speckles along walls without sealing whole rooms
    return np.asarray(ndimage.binary_dilation(walls, iterations=2), dtype=bool)


def _raycast_room_box(
    walls: np.ndarray,
    cx: float,
    cy: float,
    room_type: RoomType,
    mm_per_px: float,
    draw_w: int,
    draw_h: int,
) -> tuple[float, float, float, float]:
    """Cast N/S/E/W rays from an OCR label centroid to find enclosing structural wall bands."""
    min_w_m, max_w_m, min_h_m, max_h_m = _ROOM_DIM_BOUNDS_M.get(room_type, _DEFAULT_BOUNDS_M)
    min_half_x = max(14, int((min_w_m * 1000.0 / mm_per_px) * 0.45))
    max_half_x = max(min_half_x + 10, int((max_w_m * 1000.0 / mm_per_px) * 0.65))
    min_half_y = max(14, int((min_h_m * 1000.0 / mm_per_px) * 0.45))
    max_half_y = max(min_half_y + 10, int((max_h_m * 1000.0 / mm_per_px) * 0.65))

    icx = max(0, min(draw_w - 1, round(cx)))
    icy = max(0, min(draw_h - 1, round(cy)))
    band = 5

    def _scan(dx: int, dy: int, min_d: int, max_d: int) -> int:
        for d in range(min_d, max_d + 1):
            x = icx + dx * d
            y = icy + dy * d
            if x <= 2 or x >= draw_w - 3 or y <= 2 or y >= draw_h - 3:
                return d
            if dx != 0:
                slice_band = walls[max(0, y - band) : min(draw_h, y + band + 1), x]
            else:
                slice_band = walls[y, max(0, x - band) : min(draw_w, x + band + 1)]
            if slice_band.size > 0 and float(np.mean(slice_band)) >= 0.55:
                return d
        return round((min_d + max_d) * 0.55)

    left_d = _scan(-1, 0, min_half_x, max_half_x)
    right_d = _scan(1, 0, min_half_x, max_half_x)
    up_d = _scan(0, -1, min_half_y, max_half_y)
    down_d = _scan(0, 1, min_half_y, max_half_y)

    x0 = max(4.0, float(icx - left_d))
    x1 = min(float(draw_w - 4), float(icx + right_d))
    y0 = max(4.0, float(icy - up_d))
    y1 = min(float(draw_h - 4), float(icy + down_d))
    return x0, y0, x1, y1


def _is_clean_word(txt: str, conf: float) -> bool:
    letters = [c for c in txt if c.isalpha()]
    if len(letters) < 2:
        return False
    if len(letters) / max(len(txt), 1) < 0.72:
        return False
    # Reject 2-letter OCR specks unless known room code ("WC")
    norm = normalize_label(txt)
    if len(norm) <= 2 and norm != "wc":
        return False
    return conf >= 30.0 or len(norm) >= 5


def _parse_ocr_phrases(tsv_text: str) -> list[dict[str, Any]]:
    """Group Tesseract TSV words into horizontal phrases and merge stacked 2-line names."""
    line_groups: dict[tuple[str, str, str], list[tuple[str, int, int, int, int, float]]] = {}
    for ln in tsv_text.splitlines()[1:]:
        cols = ln.split("\t")
        if len(cols) < 12:
            continue
        raw = cols[11].strip(".,;:-_()[]{}\"'/\\| ")
        if not raw:
            continue
        try:
            conf = float(cols[10])
            x, y, w, h = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9])
        except ValueError:
            continue
        if w <= 4 or h <= 4 or not _is_clean_word(raw, conf):
            continue
        key = (cols[2], cols[3], cols[4])
        line_groups.setdefault(key, []).append((raw, x, y, w, h, conf))

    phrases: list[dict[str, Any]] = []
    for toks in line_groups.values():
        toks.sort(key=lambda t: t[1])
        text = " ".join(t[0] for t in toks).strip()
        norm = normalize_label(text)
        if not norm or norm in _NON_ROOM_TOKENS:
            continue
        phrases.append(
            {
                "text": text,
                "x0": min(t[1] for t in toks),
                "y0": min(t[2] for t in toks),
                "x1": max(t[1] + t[3] for t in toks),
                "y1": max(t[2] + t[4] for t in toks),
                "conf": sum(t[5] for t in toks) / len(toks) / 100.0,
            }
        )

    # Merge vertically stacked 2-line labels (e.g., "MASTER" over "BEDROOM", "LIVING" over "ROOM")
    phrases.sort(key=lambda p: (p["y0"], p["x0"]))
    merged: list[dict[str, Any]] = []
    used: set[int] = set()
    for i, p1 in enumerate(phrases):
        if i in used:
            continue
        cur = dict(p1)
        for j in range(i + 1, len(phrases)):
            if j in used:
                continue
            p2 = phrases[j]
            dy = p2["y0"] - cur["y1"]
            if dy < -4 or dy > 34:
                continue
            x_overlap = min(cur["x1"], p2["x1"]) - max(cur["x0"], p2["x0"])
            min_w = min(cur["x1"] - cur["x0"], p2["x1"] - p2["x0"])
            if x_overlap >= -14 and (
                x_overlap >= 0.30 * max(min_w, 1) or abs(cur["x0"] - p2["x0"]) < 28
            ):
                cur["text"] = f"{cur['text']} {p2['text']}"
                cur["x0"] = min(cur["x0"], p2["x0"])
                cur["y0"] = min(cur["y0"], p2["y0"])
                cur["x1"] = max(cur["x1"], p2["x1"])
                cur["y1"] = max(cur["y1"], p2["y1"])
                cur["conf"] = (cur["conf"] + p2["conf"]) * 0.5
                used.add(j)
                break
        merged.append(cur)
    return merged


def _deoverlap_boxes(rooms: list[AutoDetectedRoom], mm_per_px: float) -> list[AutoDetectedRoom]:
    """Gently trim pairwise box overlaps along the shallower penetration axis."""
    boxes = [[r.x0_px, r.y0_px, r.x1_px, r.y1_px] for r in rooms]
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            ax0, ay0, ax1, ay1 = boxes[i]
            bx0, by0, bx1, by1 = boxes[j]
            ox = min(ax1, bx1) - max(ax0, bx0)
            oy = min(ay1, by1) - max(ay0, by0)
            if ox <= 2.0 or oy <= 2.0:
                continue
            if ox < oy:
                mid = (max(ax0, bx0) + min(ax1, bx1)) * 0.5
                if (ax0 + ax1) <= (bx0 + bx1):
                    if mid - ax0 >= 24 and bx1 - mid >= 24:
                        boxes[i][2] = mid
                        boxes[j][0] = mid
                elif mid - bx0 >= 24 and ax1 - mid >= 24:
                    boxes[j][2] = mid
                    boxes[i][0] = mid
            else:
                mid = (max(ay0, by0) + min(ay1, by1)) * 0.5
                if (ay0 + ay1) <= (by0 + by1):
                    if mid - ay0 >= 24 and by1 - mid >= 24:
                        boxes[i][3] = mid
                        boxes[j][1] = mid
                elif mid - by0 >= 24 and ay1 - mid >= 24:
                    boxes[j][3] = mid
                    boxes[i][1] = mid

    out: list[AutoDetectedRoom] = []
    for r, (x0, y0, x1, y1) in zip(rooms, boxes, strict=True):
        w_m = max(0.8, (x1 - x0) * mm_per_px / 1000.0)
        h_m = max(0.8, (y1 - y0) * mm_per_px / 1000.0)
        out.append(
            r.model_copy(
                update={
                    "x0_px": round(x0, 1),
                    "y0_px": round(y0, 1),
                    "x1_px": round(x1, 1),
                    "y1_px": round(y1, 1),
                    "area_m2": round(max(0.8, w_m * h_m), 2),
                }
            )
        )
    return out


def detect_floor_rooms_on_page(
    pdf_path: Path,
    page_no: int,
    *,
    floor_label: str = "GF",
    title_hint: str = "",
    detected_scale: int = 100,
    submain_m: float = 10.0,
    canvas_max_width_px: int = 1800,
) -> AutoDetectedFloor:
    """Detect room labels & wall-bounded boxes on one scanned PDF page in canvas pixel space."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        if page_no < 1 or page_no > len(doc):
            raise ValueError(f"Requested page {page_no} out of range (1..{len(doc)}).")
        pg = doc[page_no - 1]
        w_pt, h_pt = pg.get_size()
        # Compute exact canvas image dimensions matching render_pdf_page_image (max 1800px)
        dpi_canvas = max(24, min(180, round(canvas_max_width_px * 72.0 / max(float(w_pt), 72.0))))
        canvas_w = round(float(w_pt) * dpi_canvas / 72.0)
        canvas_h = round(float(h_pt) * dpi_canvas / 72.0)
        if canvas_w > canvas_max_width_px:
            canvas_h = max(1, round(canvas_h * (canvas_max_width_px / float(canvas_w))))
            canvas_w = canvas_max_width_px

        paper_w_mm = (float(w_pt) / 72.0) * 25.4
        mm_per_px = round((paper_w_mm * float(detected_scale)) / max(float(canvas_w), 1.0), 3)

        if not is_ocr_available():
            return AutoDetectedFloor(
                page_no=page_no,
                floor=floor_label,
                title_hint=title_hint or f"Page {page_no}",
                submain_m=submain_m,
                detected_scale=detected_scale,
                mm_per_px=mm_per_px,
                image_width_px=canvas_w,
                image_height_px=canvas_h,
                rooms=[],
            )

        # Render high-res grayscale for crisp OCR (3000px wide) & wall mask at canvas resolution
        ocr_scale = min(3.0, 3000.0 / max(float(w_pt), 1.0))
        hi_img = pg.render(scale=ocr_scale).to_pil().convert("L")
        hi_w, hi_h = hi_img.size
        crop_w = int(hi_w * 0.74)
        crop_h = int(hi_h * 0.90)
        ocr_crop = ImageOps.autocontrast(hi_img.crop((0, 0, crop_w, crop_h)))

        wall_img = hi_img.resize((canvas_w, canvas_h))
        walls = _build_wall_mask(wall_img)
    finally:
        doc.close()

    with tempfile.TemporaryDirectory(prefix="cyelec_ocr_pg_") as td:
        img_p = Path(td) / f"p{page_no}.png"
        ocr_crop.save(img_p)
        tsv = _run_tesseract(img_p, psm="11", tsv=True)

    phrases = _parse_ocr_phrases(tsv)
    rt_std = load_standards().room_templates
    scale_x = float(canvas_w) / max(float(hi_w), 1.0)
    scale_y = float(canvas_h) / max(float(hi_h), 1.0)
    draw_w_canvas = int(canvas_w * 0.74)
    draw_h_canvas = int(canvas_h * 0.90)

    detected: list[AutoDetectedRoom] = []
    seen_centers: list[tuple[float, float]] = []
    for ph in phrases:
        res = classify_room_label(ph["text"], rt_std)
        if res.method == "unclassified_default":
            continue
        cx = ((ph["x0"] + ph["x1"]) * 0.5) * scale_x
        cy = ((ph["y0"] + ph["y1"]) * 0.5) * scale_y
        if any(abs(cx - sx) < 35 and abs(cy - sy) < 28 for sx, sy in seen_centers):
            continue
        seen_centers.append((cx, cy))
        x0, y0, x1, y1 = _raycast_room_box(
            walls, cx, cy, res.normalized_type, mm_per_px, draw_w_canvas, draw_h_canvas
        )
        area_m2 = ((x1 - x0) * mm_per_px / 1000.0) * ((y1 - y0) * mm_per_px / 1000.0)
        detected.append(
            AutoDetectedRoom(
                label=ph["text"],
                room_type=res.normalized_type,
                x0_px=round(x0, 1),
                y0_px=round(y0, 1),
                x1_px=round(x1, 1),
                y1_px=round(y1, 1),
                area_m2=round(max(1.0, area_m2), 2),
                confidence=round(min(0.99, max(0.35, float(ph["conf"]))), 2),
            )
        )

    detected = _deoverlap_boxes(detected, mm_per_px)
    db_px: tuple[float, float] | None = None
    if detected:
        pref = next(
            (
                r
                for r in detected
                if r.room_type in (RoomType.CORRIDOR, RoomType.UTILITY, RoomType.PLANT_ROOM)
            ),
            detected[0],
        )
        db_px = (
            round((pref.x0_px + pref.x1_px) * 0.5, 1),
            round((pref.y0_px + pref.y1_px) * 0.5, 1),
        )

    return AutoDetectedFloor(
        page_no=page_no,
        floor=floor_label,
        title_hint=title_hint or f"Page {page_no}",
        submain_m=submain_m,
        detected_scale=detected_scale,
        mm_per_px=mm_per_px,
        image_width_px=canvas_w,
        image_height_px=canvas_h,
        db_px=db_px,
        rooms=detected,
    )


def auto_analyze_scanned_pdf(
    pdf_path: Path,
    *,
    target_pages: list[int] | None = None,
    max_floors: int = 4,
) -> AutoDetectedBlueprintResponse:
    """Auto-classify scanned architectural PDF pages and extract candidate rooms per floor."""
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf_path))
    page_count = len(doc)
    doc.close()
    if page_count == 0:
        raise ValueError("Uploaded PDF contains zero pages.")

    if not is_ocr_available():
        return AutoDetectedBlueprintResponse(
            ocr_available=False,
            detected_floors=[],
            summary=(
                "Tesseract OCR unavailable on server — trace rooms manually on calibrated canvas."
            ),
        )

    title_map = ocr_classify_scanned_pages(pdf_path, page_count)
    if target_pages:
        selected = [p for p in target_pages if 1 <= p <= page_count][:max_floors]
    else:
        floor_pages = [
            p for p, (_, role, _, _) in sorted(title_map.items()) if role == "floor_plan"
        ]
        if not floor_pages:
            floor_pages = [2] if page_count >= 2 else [1]
        # Order logically: B1 -> GF -> 1F -> 2F
        order_rank = {"B2": 0, "B1": 1, "GF": 2, "1F": 3, "2F": 4, "3F": 5}
        floor_pages.sort(
            key=lambda p: (order_rank.get(title_map.get(p, ("", "unknown", "GF", None))[2], 9), p)
        )
        selected = floor_pages[:max_floors]

    def _submain_for(fl: str, idx: int) -> float:
        if fl == "B1":
            return 6.0
        if fl == "GF":
            return 10.0
        if fl == "1F":
            return 16.0
        return 10.0 + idx * 5.0

    def _run_floor(args: tuple[int, int]) -> AutoDetectedFloor:
        idx, pno = args
        hint, _, fl_lbl, det_sc = title_map.get(
            pno, (f"Page {pno}", "floor_plan", "GF" if idx == 0 else f"{idx}F", 100)
        )
        return detect_floor_rooms_on_page(
            pdf_path,
            pno,
            floor_label=fl_lbl,
            title_hint=hint,
            detected_scale=det_sc or 100,
            submain_m=_submain_for(fl_lbl, idx),
        )

    with ThreadPoolExecutor(max_workers=min(3, max(1, len(selected)))) as pool:
        floors = list(pool.map(_run_floor, list(enumerate(selected))))

    total_rooms = sum(len(f.rooms) for f in floors)
    fl_names = ", ".join(f"{f.floor} (P{f.page_no}: {len(f.rooms)} rooms)" for f in floors)
    summary = (
        f"Auto-detected {len(floors)} floor plan(s) and {total_rooms} rooms "
        f"via EN+EL OCR: {fl_names}."
        if total_rooms > 0
        else (
            f"Identified {len(floors)} floor plan page(s); "
            "review scale & add/adjust rooms on canvas."
        )
    )
    return AutoDetectedBlueprintResponse(
        ocr_available=True,
        detected_floors=floors,
        summary=summary,
    )
