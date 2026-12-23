"""High-speed C++ PDFium vector path, text-word & raster-image extractor for architectural PDFs.

Replaces pure-Python pdfminer/pdfplumber parsing on dense CAD PDFs (50x-300x faster):
- Traverses FPDF_PAGEOBJ_PATH and nested FPDF_PAGEOBJ_FORM XObjects with exact affine matrices.
- Recognizes both CAD stroked wall lines (with scaled stroke width) and solid-filled wall bars
  exported by Revit/ArchiCAD/AutoCAD (fill != 0, stroke == 0).
- Measures embedded FPDF_PAGEOBJ_IMAGE page coverage so raster floorplans wrapped inside vector
  title-block frames are accurately routed to the scanned OCR/CV pipeline.
- Extracts exact character-level word bounding boxes and JPEG preview images directly via PDFium.
"""

from __future__ import annotations

import base64
import ctypes
import io
import math
import threading
from dataclasses import dataclass
from typing import Any

import pypdfium2 as pdfium
import pypdfium2.raw as raw

# libpdfium (C++ PDFium) uses process-global state and is NOT thread-safe across concurrent
# worker threads (e.g. concurrent FPDF_ImportPages / render calls in FastAPI/Cloud Run).
PDFIUM_LOCK = threading.RLock()

_Matrix2D = tuple[float, float, float, float, float, float]
_IDENTITY_MATRIX: _Matrix2D = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_SegmentPt = tuple[tuple[float, float], tuple[float, float], float]


@dataclass(frozen=True)
class PdfiumPageStats:
    """Fast structural object summary for one PDF page."""

    width_pt: float
    height_pt: float
    segment_count: int
    thick_segment_count: int
    image_count: int
    max_image_coverage: float
    text_words: list[dict[str, Any]]
    segments_pt: list[_SegmentPt] | None = None


def _compose_matrix(outer: _Matrix2D, inner: _Matrix2D) -> _Matrix2D:
    a1, b1, c1, d1, e1, f1 = outer
    a2, b2, c2, d2, e2, f2 = inner
    return (
        a1 * a2 + c1 * b2,
        b1 * a2 + d1 * b2,
        a1 * c2 + c1 * d2,
        b1 * c2 + d1 * d2,
        a1 * e2 + c1 * f2 + e1,
        b1 * e2 + d1 * f2 + f1,
    )


def _get_object_matrix(obj: Any) -> _Matrix2D:
    mat = raw.FS_MATRIX()
    if raw.FPDFPageObj_GetMatrix(obj, ctypes.byref(mat)):
        return (
            float(mat.a),
            float(mat.b),
            float(mat.c),
            float(mat.d),
            float(mat.e),
            float(mat.f),
        )
    return _IDENTITY_MATRIX


@dataclass(frozen=True)
class _PageCoordBox:
    """Unrotated MediaBox dimensions + display rotation for exact PDF-to-display projection."""

    mb_x0: float
    mb_y0: float
    mb_w: float
    mb_h: float
    rot: int
    disp_w: float
    disp_h: float


def _page_coord_box(page: pdfium.PdfPage) -> _PageCoordBox:
    disp_w_raw, disp_h_raw = page.get_size()
    disp_w, disp_h = float(disp_w_raw), float(disp_h_raw)
    get_rot = getattr(page, "get_rotation", None)
    rot = int(get_rot()) % 360 if callable(get_rot) else 0
    try:
        x0, y0, x1, y1 = page.get_mediabox()
        mb_x0, mb_y0 = float(x0), float(y0)
        mb_w, mb_h = max(float(x1) - mb_x0, 1.0), max(float(y1) - mb_y0, 1.0)
    except Exception:
        mb_x0, mb_y0 = 0.0, 0.0
        if rot in (90, 270):
            mb_w, mb_h = disp_h, disp_w
        else:
            mb_w, mb_h = disp_w, disp_h
    return _PageCoordBox(
        mb_x0=mb_x0,
        mb_y0=mb_y0,
        mb_w=mb_w,
        mb_h=mb_h,
        rot=rot,
        disp_w=disp_w,
        disp_h=disp_h,
    )


def _pdf_xy_to_display(x_pdf: float, y_pdf: float, cbox: _PageCoordBox) -> tuple[float, float]:
    """Project unrotated PDF user-space (bottom-left) to upright top-down display coordinates."""
    u = x_pdf - cbox.mb_x0
    v = y_pdf - cbox.mb_y0
    if cbox.rot == 90:
        return (v, u)
    if cbox.rot == 180:
        return (cbox.mb_w - u, v)
    if cbox.rot == 270:
        return (cbox.mb_h - v, cbox.mb_w - u)
    return (u, cbox.mb_h - v)


def _transform_pt(mat: _Matrix2D, px: float, py: float, cbox: _PageCoordBox) -> tuple[float, float]:
    a, b, c, d, e, f = mat
    x_pdf = a * px + c * py + e
    y_pdf = b * px + d * py + f
    return _pdf_xy_to_display(x_pdf, y_pdf, cbox)


def _get_object_bounds_pt(obj: Any) -> tuple[float, float, float, float]:
    left = ctypes.c_float()
    bottom = ctypes.c_float()
    right = ctypes.c_float()
    top = ctypes.c_float()
    if raw.FPDFPageObj_GetBounds(
        obj,
        ctypes.byref(left),
        ctypes.byref(bottom),
        ctypes.byref(right),
        ctypes.byref(top),
    ):
        return (float(left.value), float(bottom.value), float(right.value), float(top.value))
    return (0.0, 0.0, 0.0, 0.0)


def _extract_path_object_segments(
    obj: Any,
    parent_mat: _Matrix2D,
    cbox: _PageCoordBox,
    out_segs: list[_SegmentPt],
    *,
    max_segs_per_path: int = 256,
    min_seg_len_pt: float = 1.5,
) -> None:
    """Extract stroked or solid-filled CAD wall segments from one FPDF_PAGEOBJ_PATH."""
    n_segs = int(raw.FPDFPath_CountSegments(obj))
    if n_segs < 2 or n_segs > max_segs_per_path:
        return

    fill_mode = ctypes.c_int(0)
    stroke = ctypes.c_int(0)
    if not raw.FPDFPath_GetDrawMode(obj, ctypes.byref(fill_mode), ctypes.byref(stroke)):
        return
    is_stroked = int(stroke.value) != 0
    is_filled = int(fill_mode.value) != raw.FPDF_FILLMODE_NONE
    if not is_stroked and not is_filled:
        return

    mat = _compose_matrix(parent_mat, _get_object_matrix(obj))
    det = abs(mat[0] * mat[3] - mat[1] * mat[2])
    scale_factor = math.sqrt(det) if det > 1e-12 else 1.0

    # Determine effective CAD pen weight (treating narrow solid-filled Revit/ArchiCAD wall bars
    # as thick structural wall edges >= 0.50 pt). High-saturation colored strokes (magenta benches,
    # bright red/green/cyan MEP/annotation overlays) are tagged with negative linewidth so
    # achromatic structural wall/partition fusion ignores them while sign detection still sees them.
    if is_stroked:
        sw = ctypes.c_float(0.0)
        raw.FPDFPageObj_GetStrokeWidth(obj, ctypes.byref(sw))
        eff_lw = max(0.05, float(sw.value) * scale_factor)
        cr = ctypes.c_uint(0)
        cg = ctypes.c_uint(0)
        cb = ctypes.c_uint(0)
        ca = ctypes.c_uint(255)
        if raw.FPDFPageObj_GetStrokeColor(
            obj, ctypes.byref(cr), ctypes.byref(cg), ctypes.byref(cb), ctypes.byref(ca)
        ):
            r_v, g_v, b_v = int(cr.value), int(cg.value), int(cb.value)
            # Only tag pure neon magenta (#FF00FF cabinetry/equipment overlays); preserve cyan/blue
            # which UK/EU architectural PDFs routinely use for proposed new partition walls!
            if r_v >= 220 and b_v >= 220 and g_v <= 50:
                eff_lw = -eff_lw
    else:
        bx0, by0, bx1, by1 = _get_object_bounds_pt(obj)
        bw = abs(bx1 - bx0)
        bh = abs(by1 - by0)
        long_b = max(bw, bh)
        short_b = min(bw, bh)
        # Skip sheet frames and tiny outlined-font vector glyphs (long_b < 8 pt)
        if long_b > 0.86 * max(cbox.disp_w, cbox.disp_h) or long_b < 8.0:
            return
        aspect = long_b / max(short_b, 0.2)
        if n_segs <= 16 and 0.8 <= short_b <= 24.0 and (aspect >= 2.0 or long_b >= 18.0):
            eff_lw = max(0.50, short_b * 0.25)
        elif n_segs <= 32 and long_b >= 10.0:
            eff_lw = 0.20
        else:
            return

    max_edge_pt = 0.86 * max(cbox.disp_w, cbox.disp_h)
    cur_pt: tuple[float, float] | None = None
    sub_start: tuple[float, float] | None = None
    bezier_buf: list[tuple[float, float]] = []
    px = ctypes.c_float()
    py = ctypes.c_float()

    def _emit(
        p0: tuple[float, float], p1: tuple[float, float], *, min_len: float | None = None
    ) -> None:
        seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        floor_len = min_seg_len_pt if min_len is None else min_len
        if floor_len <= seg_len <= max_edge_pt:
            out_segs.append((p0, p1, eff_lw))

    for i in range(n_segs):
        seg = raw.FPDFPath_GetPathSegment(obj, i)
        if not seg:
            continue
        if not raw.FPDFPathSegment_GetPoint(seg, ctypes.byref(px), ctypes.byref(py)):
            continue
        pt = _transform_pt(mat, float(px.value), float(py.value), cbox)
        stype = int(raw.FPDFPathSegment_GetType(seg))
        is_closed = bool(raw.FPDFPathSegment_GetClose(seg))

        if stype == raw.FPDF_SEGMENT_MOVETO:
            bezier_buf.clear()
            cur_pt = pt
            sub_start = pt
        elif stype == raw.FPDF_SEGMENT_LINETO:
            bezier_buf.clear()
            if cur_pt is not None:
                _emit(cur_pt, pt)
            cur_pt = pt
            if is_closed and sub_start is not None:
                _emit(cur_pt, sub_start)
                cur_pt = sub_start
        elif stype == raw.FPDF_SEGMENT_BEZIERTO:
            bezier_buf.append(pt)
            if len(bezier_buf) == 3:
                end_pt = bezier_buf[2]
                if cur_pt is not None:
                    # Midpoint of cubic Bezier at t=0.5 for smooth arc/wall chords
                    c1, c2 = bezier_buf[0], bezier_buf[1]
                    mid_x = 0.125 * cur_pt[0] + 0.375 * c1[0] + 0.375 * c2[0] + 0.125 * end_pt[0]
                    mid_y = 0.125 * cur_pt[1] + 0.375 * c1[1] + 0.375 * c2[1] + 0.125 * end_pt[1]
                    mid_pt = (mid_x, mid_y)
                    _emit(cur_pt, mid_pt, min_len=0.6)
                    _emit(mid_pt, end_pt, min_len=0.6)
                cur_pt = end_pt
                bezier_buf.clear()
                if is_closed and sub_start is not None:
                    _emit(cur_pt, sub_start)
                    cur_pt = sub_start


def _walk_objects(
    count: int,
    getter: Any,
    parent_mat: _Matrix2D,
    cbox: _PageCoordBox,
    out_segs: list[_SegmentPt],
    image_covs: list[float],
    visited: list[int],
    *,
    depth: int = 0,
    max_depth: int = 6,
    max_total_segs: int = 25_000,
    max_objects: int = 35_000,
) -> None:
    """Recursively traverse PDFium page & Form XObject children with bounded object budget."""
    page_area = max(cbox.mb_w * cbox.mb_h, 1.0)
    for i in range(count):
        if visited[0] >= max_objects:
            return
        if len(out_segs) >= max_total_segs and visited[0] >= 2_000:
            return
        visited[0] += 1
        obj = getter(i)
        if not obj:
            continue
        otype = int(raw.FPDFPageObj_GetType(obj))
        if otype == raw.FPDF_PAGEOBJ_PATH:
            if len(out_segs) < max_total_segs:
                _extract_path_object_segments(obj, parent_mat, cbox, out_segs)
        elif otype == raw.FPDF_PAGEOBJ_IMAGE:
            l_pt, b_pt, r_pt, t_pt = _get_object_bounds_pt(obj)
            det = abs(parent_mat[0] * parent_mat[3] - parent_mat[1] * parent_mat[2])
            cov = abs((r_pt - l_pt) * (t_pt - b_pt)) * (det if det > 1e-9 else 1.0) / page_area
            image_covs.append(min(1.0, cov))
        elif otype == raw.FPDF_PAGEOBJ_FORM and depth < max_depth:
            fmat = _compose_matrix(parent_mat, _get_object_matrix(obj))
            n_sub = int(raw.FPDFFormObj_CountObjects(obj))
            if n_sub > 0:
                _walk_objects(
                    n_sub,
                    lambda idx, form=obj: raw.FPDFFormObj_GetObject(form, idx),
                    fmat,
                    cbox,
                    out_segs,
                    image_covs,
                    visited,
                    depth=depth + 1,
                    max_depth=max_depth,
                    max_total_segs=max_total_segs,
                    max_objects=max_objects,
                )


def extract_pdfium_page_segments_and_images(
    page: pdfium.PdfPage,
    *,
    max_total_segs: int = 25_000,
    max_objects: int = 35_000,
) -> tuple[list[_SegmentPt], int, float]:
    """Extract top-down vector segments plus (image_count, max_image_coverage) via C++ PDFium."""
    cbox = _page_coord_box(page)
    n_objs = int(raw.FPDFPage_CountObjects(page.raw))
    segs: list[_SegmentPt] = []
    img_covs: list[float] = []
    visited = [0]
    if n_objs > 0:
        _walk_objects(
            n_objs,
            lambda idx: raw.FPDFPage_GetObject(page.raw, idx),
            _IDENTITY_MATRIX,
            cbox,
            segs,
            img_covs,
            visited,
            max_total_segs=max_total_segs,
            max_objects=max_objects,
        )
    max_cov = max(img_covs) if img_covs else 0.0
    return segs, len(img_covs), max_cov


def _char_box_display(
    left: float, bottom: float, right: float, top: float, cbox: _PageCoordBox
) -> tuple[float, float, float, float]:
    """Project an unrotated PDFium char box onto upright top-down display coordinates."""
    dx0, dy0 = _pdf_xy_to_display(left, bottom, cbox)
    dx1, dy1 = _pdf_xy_to_display(right, top, cbox)
    return (min(dx0, dx1), max(dx0, dx1), min(dy0, dy1), max(dy0, dy1))


def _chars_belong_to_same_word(
    prev_box: tuple[float, float, float, float],
    cur_box: tuple[float, float, float, float],
) -> bool:
    """Return True if two consecutive glyph boxes belong to the same horizontal or vertical word."""
    prev_cx0, prev_cx1, prev_ctop, prev_cbot = prev_box
    cx0, cx1, ctop, cbot = cur_box
    ch_h = max(prev_cbot - prev_ctop, cbot - ctop, 3.0)
    ch_w = max(prev_cx1 - prev_cx0, cx1 - cx0, 3.0)
    same_h_line = abs(ctop - prev_ctop) <= max(4.0, ch_h * 0.75)
    h_max = max(3.5, ch_h * 0.65)
    # Accept both LTR and RTL-after-rotation CAD glyph streams on the same baseline
    close_h = (-ch_h * 0.6 <= (cx0 - prev_cx1) <= h_max) or (
        -ch_h * 0.6 <= (prev_cx0 - cx1) <= h_max
    )
    same_v_col = abs(cx0 - prev_cx0) <= max(4.0, ch_w * 0.75)
    v_max = max(3.5, ch_w * 0.65)
    close_v = (-ch_w * 0.6 <= (ctop - prev_cbot) <= v_max) or (
        -ch_w * 0.6 <= (prev_ctop - cbot) <= v_max
    )
    return (same_h_line and close_h) or (same_v_col and close_v)


def extract_pdfium_words(
    page: pdfium.PdfPage,
    *,
    max_chars: int = 25_000,
) -> list[dict[str, Any]]:
    """Extract pdfplumber-compatible word dicts {text, x0, x1, top, bottom} via C++ PDFium."""
    cbox = _page_coord_box(page)
    tp = page.get_textpage()
    try:
        n_chars = min(int(raw.FPDFText_CountChars(tp.raw)), max_chars)
        if n_chars <= 0:
            return []

        words: list[dict[str, Any]] = []
        cur_chars: list[str] = []
        cur_x0 = 0.0
        cur_x1 = 0.0
        cur_top = 0.0
        cur_bot = 0.0
        prev_box = (0.0, 0.0, 0.0, 0.0)

        left = ctypes.c_double()
        right = ctypes.c_double()
        bottom = ctypes.c_double()
        top = ctypes.c_double()

        def _flush() -> None:
            if cur_chars:
                words.append(
                    {
                        "text": "".join(cur_chars),
                        "x0": cur_x0,
                        "x1": cur_x1,
                        "top": cur_top,
                        "bottom": cur_bot,
                    }
                )
                cur_chars.clear()

        i = 0
        while i < n_chars:
            code = int(raw.FPDFText_GetUnicode(tp.raw, i))
            char_idx = i
            i += 1
            if code <= 32 or code in (0x00A0, 0xFEFF, 0xFFFE, 0xFFFF):
                _flush()
                continue
            # FPDFText_GetUnicode returns raw UTF-16 code units; pair valid high+low surrogates
            # and skip unpaired surrogates so lone surrogates can never enter Pydantic strings.
            if 0xD800 <= code <= 0xDBFF:
                if i < n_chars:
                    low_code = int(raw.FPDFText_GetUnicode(tp.raw, i))
                    if 0xDC00 <= low_code <= 0xDFFF:
                        i += 1
                        code = 0x10000 + ((code - 0xD800) << 10) + (low_code - 0xDC00)
                    else:
                        _flush()
                        continue
                else:
                    _flush()
                    continue
            elif 0xDC00 <= code <= 0xDFFF or code > 0x10FFFF:
                _flush()
                continue
            ch = chr(code)
            if not raw.FPDFText_GetCharBox(
                tp.raw,
                char_idx,
                ctypes.byref(left),
                ctypes.byref(right),
                ctypes.byref(bottom),
                ctypes.byref(top),
            ):
                _flush()
                continue
            cur_box = _char_box_display(
                float(left.value), float(bottom.value), float(right.value), float(top.value), cbox
            )
            cx0, cx1, ctop, cbot = cur_box

            if cur_chars and not _chars_belong_to_same_word(prev_box, cur_box):
                _flush()

            if not cur_chars:
                cur_x0, cur_x1, cur_top, cur_bot = cx0, cx1, ctop, cbot
            else:
                cur_x0 = min(cur_x0, cx0)
                cur_x1 = max(cur_x1, cx1)
                cur_top = min(cur_top, ctop)
                cur_bot = max(cur_bot, cbot)
            prev_box = cur_box
            cur_chars.append(ch)

        _flush()
        return words
    finally:
        tp.close()


def inspect_pdfium_page(page: pdfium.PdfPage) -> PdfiumPageStats:
    """Return fast C++ PDFium structural vector, raster-image & text summary for one page."""
    w_pt, h_pt = page.get_size()
    segs, img_cnt, max_cov = extract_pdfium_page_segments_and_images(
        page, max_total_segs=4_000, max_objects=35_000
    )
    thick_cnt = sum(1 for _a, _b, lw in segs if lw >= 0.35)
    words = extract_pdfium_words(page)
    return PdfiumPageStats(
        width_pt=float(w_pt),
        height_pt=float(h_pt),
        segment_count=len(segs),
        thick_segment_count=thick_cnt,
        image_count=img_cnt,
        max_image_coverage=max_cov,
        text_words=words,
        segments_pt=segs if len(segs) < 4_000 else None,
    )


MAX_PDFIUM_RENDER_PIXELS = 16_000_000


def bounded_pdfium_scale(
    w_pt: float,
    h_pt: float,
    *,
    target_max_dim_px: float,
    max_scale: float,
    min_scale: float = 0.05,
    max_pixels: int = MAX_PDFIUM_RENDER_PIXELS,
) -> float:
    """Compute a safe PDFium render scale that never exceeds ``max_pixels`` on huge MediaBoxes."""
    safe_w = max(float(w_pt), 1.0)
    safe_h = max(float(h_pt), 1.0)
    max_dim = max(safe_w, safe_h, 72.0)
    desired = max(min_scale, min(max_scale, float(target_max_dim_px) / max_dim))
    pixel_cap_scale = math.sqrt(float(max_pixels) / (safe_w * safe_h))
    return max(1e-4, min(desired, pixel_cap_scale))


def render_pdfium_page_jpeg_data_url(
    page: pdfium.PdfPage,
    *,
    max_width_px: int,
    quality: int = 75,
) -> tuple[str, int, int]:
    """Render a PDFium page directly to a compact RGB JPEG data URL."""
    w_pt, h_pt = page.get_size()
    min_scale = 0.15 if max_width_px <= 400 else 0.30
    scale = bounded_pdfium_scale(
        w_pt,
        h_pt,
        target_max_dim_px=float(max_width_px),
        max_scale=2.5,
        min_scale=min_scale,
    )
    is_thumb = max_width_px <= 400
    bmp = page.render(
        scale=scale,
        no_smoothpath=is_thumb,
        no_smoothtext=is_thumb,
    )
    try:
        img = bmp.to_pil().convert("RGB")
    finally:
        bmp.close()
    try:
        if img.width > max_width_px:
            new_h = max(1, round(img.height * (max_width_px / float(img.width))))
            resized = img.resize((max_width_px, new_h))
            img.close()
            img = resized
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=quality, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/jpeg;base64,{b64}", int(img.width), int(img.height)
    finally:
        img.close()
