"""Unified Vector + Raster Structural Wall-Axis Extractor & Gridded Plan Renderer.

Provides deterministic geometric ground truth for the Hybrid Neuro-Symbolic Plan-to-CAD Agent:
- Renders any PDF page, DXF modelspace, or raster image with a 0..1000 coordinate ruler grid.
- Extracts exact horizontal/vertical structural wall axes from PDFium vector paths and DXF
  entities, fused with SciPy morphological dark-wall ridges for scanned/brochure plans.
- Sanitizes untrusted text snippets extracted from drawings to neutralize prompt injection.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageDraw, ImageOps
from scipy import ndimage

from cyelec.ingest.pdf_pdfium_extract import (
    PDFIUM_LOCK,
    extract_pdfium_page_segments_and_images,
    extract_pdfium_words,
)

logger = logging.getLogger(__name__)

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+")
_INJECTION_RE = re.compile(
    r"(?:ignore\s+previous|system\s*:|assistant\s*:|<\s*/?\s*script)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WallAxis:
    """One detected horizontal or vertical structural wall axis in 0..1000 grid coords."""

    orientation: Literal["V", "H"]
    coord: float
    span_min: float
    span_max: float
    strength: float
    source: Literal["vector", "raster"]


@dataclass
class CroppedPlanContext:
    """Rendered floorplan viewport + metadata + extracted structural wall snap axes."""

    image: Image.Image
    crop_w_px: int
    crop_h_px: int
    page_w_pt: float | None = None
    page_h_pt: float | None = None
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0)
    axes_v: list[WallAxis] = field(default_factory=list)
    axes_h: list[WallAxis] = field(default_factory=list)
    wall_mask: np.ndarray | None = None
    text_hints: list[str] = field(default_factory=list)


def sanitize_untrusted_drawing_texts(raw_texts: list[str], *, max_items: int = 80) -> list[str]:
    """Sanitize raw CAD/PDF/OCR text strings before passing them as untrusted VLM data."""
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in raw_texts:
        txt = _CTRL_RE.sub(" ", raw.replace("%%u", "").replace("%%U", "")).strip()
        if not txt or len(txt) > 48:
            continue
        if _INJECTION_RE.search(txt):
            continue
        key = txt.lower()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(txt)
        if len(cleaned) >= max_items:
            break
    return cleaned


def draw_ruler_grid(img: Image.Image, step: int = 50) -> Image.Image:
    """Draw a subtle 0..1000 coordinate ruler grid and border ticks onto a copy of ``img``."""
    w, h = img.size
    margin = 34
    canvas = Image.new("RGB", (w + 2 * margin, h + 2 * margin), (250, 250, 252))
    canvas.paste(img, (margin, margin))
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    dr = ImageDraw.Draw(overlay)

    for g in range(0, 1001, step):
        x = margin + round(g / 1000.0 * w)
        y = margin + round(g / 1000.0 * h)
        major = g % 100 == 0
        col = (0, 130, 220, 65 if major else 26)
        dr.line([(x, margin), (x, margin + h)], fill=col, width=1)
        dr.line([(margin, y), (margin + w, y)], fill=col, width=1)
        if major or g in (50, 950):
            lbl = str(g)
            dr.text((x - 10, 8), lbl, fill=(10, 40, 120, 255))
            dr.text((x - 10, margin + h + 8), lbl, fill=(10, 40, 120, 255))
            dr.text((4, y - 6), lbl, fill=(10, 40, 120, 255))
            dr.text((margin + w + 4, y - 6), lbl, fill=(10, 40, 120, 255))

    dr.rectangle([margin, margin, margin + w, margin + h], outline=(10, 40, 120, 220), width=2)
    return Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB")


def _clamp_crop_norm(
    crop_norm: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    x0 = max(0.0, min(980.0, float(crop_norm[0])))
    y0 = max(0.0, min(980.0, float(crop_norm[1])))
    x1 = max(x0 + 20.0, min(1000.0, float(crop_norm[2])))
    y1 = max(y0 + 20.0, min(1000.0, float(crop_norm[3])))
    return (x0, y0, x1, y1)


def render_pdf_overview(pdf_path: Path, page_index: int = 0, max_dim: int = 1400) -> Image.Image:
    """Render one full PDF page to RGB PIL image for Stage 1 sheet triage."""
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_path)
        try:
            if page_index < 0 or page_index >= len(doc):
                raise ValueError(
                    f"PDF page_index {page_index} out of range (pages={len(doc)})."
                )
            pg = doc[page_index]
            pw, ph = pg.get_size()
            scale = min(max_dim / max(float(pw), float(ph), 1.0), 2.5)
            rendered: Image.Image = pg.render(scale=scale).to_pil().convert("RGB")
            return rendered
        finally:
            doc.close()


def render_pdf_crop_context(
    pdf_path: Path,
    page_index: int = 0,
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0),
    max_dim: int = 1600,
) -> CroppedPlanContext:
    """Render a cropped PDF floorplan viewport and extract fused vector + raster wall snap axes."""
    cn = _clamp_crop_norm(crop_norm)
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_path)
        try:
            if page_index < 0 or page_index >= len(doc):
                raise ValueError(
                    f"PDF page_index {page_index} out of range (pages={len(doc)})."
                )
            pg = doc[page_index]
            page_w_pt, page_h_pt = float(pg.get_size()[0]), float(pg.get_size()[1])
            scale = min(2600.0 / max(page_w_pt, page_h_pt, 1.0), 3.0)
            full_img = pg.render(scale=scale).to_pil().convert("RGB")
            vec_v, vec_h = _extract_pdf_page_vector_axes(pg, page_w_pt, page_h_pt, cn)
            raw_words = _extract_pdf_crop_texts(pg, page_w_pt, page_h_pt, cn)
        finally:
            doc.close()

    fw, fh = full_img.size
    crop = full_img.crop(
        (
            round(cn[0] / 1000.0 * fw),
            round(cn[1] / 1000.0 * fh),
            round(cn[2] / 1000.0 * fw),
            round(cn[3] / 1000.0 * fh),
        )
    )
    if max(crop.size) > max_dim:
        crop.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)

    wall_mask, ras_v, ras_h = _extract_raster_wall_axes(crop)
    return CroppedPlanContext(
        image=crop,
        crop_w_px=crop.size[0],
        crop_h_px=crop.size[1],
        page_w_pt=page_w_pt,
        page_h_pt=page_h_pt,
        crop_norm=cn,
        axes_v=vec_v + ras_v,
        axes_h=vec_h + ras_h,
        wall_mask=wall_mask,
        text_hints=sanitize_untrusted_drawing_texts(raw_words),
    )


def render_raster_crop_context(
    image_path: Path,
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0),
    max_dim: int = 1600,
) -> CroppedPlanContext:
    """Load an uploaded PNG/JPG/WEBP floorplan image and extract raster wall snap ridges."""
    cn = _clamp_crop_norm(crop_norm)
    Image.MAX_IMAGE_PIXELS = 25_000_000
    with Image.open(image_path) as im:
        full_img = ImageOps.exif_transpose(im).convert("RGB")
    fw, fh = full_img.size
    crop = full_img.crop(
        (
            round(cn[0] / 1000.0 * fw),
            round(cn[1] / 1000.0 * fh),
            round(cn[2] / 1000.0 * fw),
            round(cn[3] / 1000.0 * fh),
        )
    )
    if max(crop.size) > max_dim:
        crop.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    wall_mask, ras_v, ras_h = _extract_raster_wall_axes(crop)
    return CroppedPlanContext(
        image=crop,
        crop_w_px=crop.size[0],
        crop_h_px=crop.size[1],
        crop_norm=cn,
        axes_v=ras_v,
        axes_h=ras_h,
        wall_mask=wall_mask,
        text_hints=[],
    )


def _collect_dxf_primitives(
    dxf_path: Path,
) -> tuple[list[tuple[float, float, float, float, str]], list[tuple[float, float, str]]]:
    from cyelec.ingest.dxf_sanitize import read_dxf_resilient

    doc, _was_recovered, _recover_errs = read_dxf_resilient(dxf_path)
    msp = doc.modelspace()
    segs: list[tuple[float, float, float, float, str]] = []
    texts: list[tuple[float, float, str]] = []
    max_segs = 50_000

    def _walk(ent: Any, depth: int = 0) -> None:
        if len(segs) >= max_segs or depth > 4:
            return
        t = ent.dxftype()
        layer = str(getattr(ent.dxf, "layer", "0"))
        if t == "LINE":
            segs.append((ent.dxf.start.x, ent.dxf.start.y, ent.dxf.end.x, ent.dxf.end.y, layer))
        elif t in ("LWPOLYLINE", "POLYLINE"):
            pts = (
                list(ent.get_points("xy"))
                if t == "LWPOLYLINE"
                else [(v.dxf.location.x, v.dxf.location.y) for v in ent.vertices]
            )
            for i in range(len(pts) - 1):
                segs.append((pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], layer))
            if getattr(ent, "closed", False) and len(pts) > 2:
                segs.append((pts[-1][0], pts[-1][1], pts[0][0], pts[0][1], layer))
        elif t in ("TEXT", "MTEXT"):
            p = ent.dxf.insert
            txt = ent.dxf.text if t == "TEXT" else ent.plain_text()
            texts.append((float(p.x), float(p.y), str(txt)))
        elif t == "INSERT":
            try:
                for ve in ent.virtual_entities():
                    _walk(ve, depth + 1)
            except Exception as exc:
                logger.debug("Skipping non-explodable DXF INSERT block: %s", exc)

    for ent in msp:
        _walk(ent)
    return segs, texts


def render_dxf_crop_context(
    dxf_path: Path,
    crop_norm: tuple[float, float, float, float] = (0.0, 0.0, 1000.0, 1000.0),
    max_dim: int = 1600,
) -> CroppedPlanContext:
    """Render DXF modelspace to RGB image and extract exact vector + raster wall snap axes."""
    cn = _clamp_crop_norm(crop_norm)
    segs, texts = _collect_dxf_primitives(dxf_path)
    if not segs:
        raise ValueError(f"DXF '{dxf_path.name}' contains no renderable line/polyline geometry.")

    xs = [s[0] for s in segs] + [s[2] for s in segs]
    ys = [s[1] for s in segs] + [s[3] for s in segs]
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    dx_u = max(maxx - minx, 1.0)
    dy_u = max(maxy - miny, 1.0)

    if dx_u >= dy_u:
        fw, fh = max_dim, max(400, round(max_dim * dy_u / dx_u))
    else:
        fh, fw = max_dim, max(400, round(max_dim * dx_u / dy_u))

    im = Image.new("RGB", (fw, fh), "white")
    dr = ImageDraw.Draw(im)

    def _to_px(x: float, y: float) -> tuple[float, float]:
        return ((x - minx) / dx_u * fw, fh - (y - miny) / dy_u * fh)

    raw_v: list[tuple[float, float, float, float]] = []
    raw_h: list[tuple[float, float, float, float]] = []
    noise_tokens = ("DIM", "FOOTER", "BEAM", "TEMP", "NOTE", "HATCH")
    for x1, y1, x2, y2, layer in segs:
        lu = layer.upper()
        is_wall = "WALL" in lu or "STRUCT" in lu or "MASONRY" in lu
        is_noise = any(tok in lu for tok in noise_tokens)
        col = (15, 15, 15) if is_wall else ((170, 170, 175) if is_noise else (70, 100, 150))
        dr.line([_to_px(x1, y1), _to_px(x2, y2)], fill=col, width=3 if is_wall else 1)
        if not is_noise:
            gx1, gy1 = (x1 - minx) / dx_u * 1000.0, (1.0 - (y1 - miny) / dy_u) * 1000.0
            gx2, gy2 = (x2 - minx) / dx_u * 1000.0, (1.0 - (y2 - miny) / dy_u) * 1000.0
            wgt = 3.0 if is_wall else 1.0
            if abs(gx1 - gx2) < 2.0 and abs(gy2 - gy1) > 12.0:
                raw_v.append(
                    ((gx1 + gx2) * 0.5, min(gy1, gy2), max(gy1, gy2), abs(gy2 - gy1) * wgt)
                )
            elif abs(gy1 - gy2) < 2.0 and abs(gx2 - gx1) > 12.0:
                raw_h.append(
                    ((gy1 + gy2) * 0.5, min(gx1, gx2), max(gx1, gx2), abs(gx2 - gx1) * wgt)
                )

    crop_texts: list[str] = []
    for x, y, txt in texts:
        gx, gy = (x - minx) / dx_u * 1000.0, (1.0 - (y - miny) / dy_u) * 1000.0
        clean_t = _CTRL_RE.sub(" ", txt.replace("%%u", "").replace("%%U", "")).strip()[:40]
        dr.text(_to_px(x, y), clean_t, fill=(185, 25, 25))
        if cn[0] <= gx <= cn[2] and cn[1] <= gy <= cn[3]:
            crop_texts.append(clean_t)

    crop = im.crop(
        (
            round(cn[0] / 1000.0 * fw),
            round(cn[1] / 1000.0 * fh),
            round(cn[2] / 1000.0 * fw),
            round(cn[3] / 1000.0 * fh),
        )
    )
    wall_mask, ras_v, ras_h = _extract_raster_wall_axes(crop)
    vec_v = _crop_and_cluster_axes(raw_v, "V", cn)
    vec_h = _crop_and_cluster_axes(raw_h, "H", cn)
    return CroppedPlanContext(
        image=crop,
        crop_w_px=crop.size[0],
        crop_h_px=crop.size[1],
        crop_norm=cn,
        axes_v=vec_v + ras_v,
        axes_h=vec_h + ras_h,
        wall_mask=wall_mask,
        text_hints=sanitize_untrusted_drawing_texts(crop_texts),
    )


def _crop_and_cluster_axes(
    raw: list[tuple[float, float, float, float]],
    orient: Literal["V", "H"],
    cn: tuple[float, float, float, float],
) -> list[WallAxis]:
    c0, c1 = (cn[0], cn[2]) if orient == "V" else (cn[1], cn[3])
    s0, s1 = (cn[1], cn[3]) if orient == "V" else (cn[0], cn[2])
    cd, sd = max(c1 - c0, 1.0), max(s1 - s0, 1.0)
    out: list[WallAxis] = []
    for coord, mn, mx, st in raw:
        if coord < c0 - 5.0 or coord > c1 + 5.0 or mx < s0 or mn > s1:
            continue
        nc = (coord - c0) / cd * 1000.0
        nmn = max(0.0, (mn - s0) / sd * 1000.0)
        nmx = min(1000.0, (mx - s0) / sd * 1000.0)
        if nmx - nmn >= 10.0:
            out.append(WallAxis(orient, nc, nmn, nmx, st, "vector"))
    return _cluster_wall_axes(out, tol=8.0)


def _extract_pdf_page_vector_axes(
    page: pdfium.PdfPage,
    page_w_pt: float,
    page_h_pt: float,
    cn: tuple[float, float, float, float],
) -> tuple[list[WallAxis], list[WallAxis]]:
    try:
        segs, _, _ = extract_pdfium_page_segments_and_images(page, max_total_segs=40_000)
    except Exception as exc:
        logger.debug("PDFium vector extraction skipped: %s", exc)
        return [], []

    cx0, cy0, cx1, cy1 = cn
    cdx, cdy = max(cx1 - cx0, 1.0), max(cy1 - cy0, 1.0)
    axes_v: list[WallAxis] = []
    axes_h: list[WallAxis] = []

    for (x0, y0), (x1, y1), lw in segs:
        if lw < 0:
            continue
        gx1, gx2 = (x0 / max(page_w_pt, 1.0)) * 1000.0, (x1 / max(page_w_pt, 1.0)) * 1000.0
        gy1, gy2 = (y0 / max(page_h_pt, 1.0)) * 1000.0, (y1 / max(page_h_pt, 1.0)) * 1000.0
        if max(gx1, gx2) < cx0 or min(gx1, gx2) > cx1 or max(gy1, gy2) < cy0 or min(gy1, gy2) > cy1:
            continue
        nx1, nx2 = (gx1 - cx0) / cdx * 1000.0, (gx2 - cx0) / cdx * 1000.0
        ny1, ny2 = (gy1 - cy0) / cdy * 1000.0, (gy2 - cy0) / cdy * 1000.0
        wgt = min(max(lw, 0.2) * 2.0, 4.0)
        if abs(nx1 - nx2) < 1.8 and abs(ny2 - ny1) >= 14.0:
            axes_v.append(
                WallAxis(
                    "V",
                    (nx1 + nx2) * 0.5,
                    min(ny1, ny2),
                    max(ny1, ny2),
                    abs(ny2 - ny1) * wgt,
                    "vector",
                )
            )
        elif abs(ny1 - ny2) < 1.8 and abs(nx2 - nx1) >= 14.0:
            axes_h.append(
                WallAxis(
                    "H",
                    (ny1 + ny2) * 0.5,
                    min(nx1, nx2),
                    max(nx1, nx2),
                    abs(nx2 - nx1) * wgt,
                    "vector",
                )
            )
    return _cluster_wall_axes(axes_v, tol=7.0), _cluster_wall_axes(axes_h, tol=7.0)


def _extract_pdf_crop_texts(
    page: pdfium.PdfPage,
    page_w_pt: float,
    page_h_pt: float,
    cn: tuple[float, float, float, float],
) -> list[str]:
    try:
        words = extract_pdfium_words(page)
    except Exception as exc:
        logger.debug("PDFium word extraction skipped: %s", exc)
        return []
    out: list[str] = []
    for w in words:
        wx = float(w.get("x0", 0.0)) / max(page_w_pt, 1.0) * 1000.0
        wy = float(w.get("top", 0.0)) / max(page_h_pt, 1.0) * 1000.0
        if cn[0] <= wx <= cn[2] and cn[1] <= wy <= cn[3]:
            txt = str(w.get("text", "")).strip()
            if txt:
                out.append(txt)
    return out


def _extract_raster_wall_axes(
    crop: Image.Image,
) -> tuple[np.ndarray, list[WallAxis], list[WallAxis]]:
    """Extract structural dark wall mask & local H/V wall ridges from any raster image."""
    gray = np.asarray(crop.convert("L"), dtype=np.uint8)
    h, w = gray.shape
    dark = gray < 135
    k_h = max(16, int(w * 0.022))
    k_v = max(16, int(h * 0.022))
    horiz = np.asarray(
        ndimage.binary_opening(dark, structure=np.ones((1, k_h), dtype=bool)), dtype=bool
    )
    vert = np.asarray(
        ndimage.binary_opening(dark, structure=np.ones((k_v, 1), dtype=bool)), dtype=bool
    )
    thick = np.asarray(
        ndimage.binary_opening(dark, structure=np.ones((3, 3), dtype=bool)), dtype=bool
    )
    wall_mask = horiz | vert | thick

    axes_v: list[WallAxis] = []
    lbl_v, _ = ndimage.label(ndimage.binary_dilation(vert, structure=np.ones((3, 5), dtype=bool)))
    for sl in ndimage.find_objects(lbl_v)[:400]:
        if sl is None:
            continue
        ys, xs = sl
        span_y, thick_x = ys.stop - ys.start, xs.stop - xs.start
        if span_y >= max(20, int(h * 0.03)) and thick_x <= max(35, int(w * 0.04)):
            cx = (xs.start + xs.stop) * 0.5 / max(w, 1) * 1000.0
            axes_v.append(
                WallAxis(
                    "V",
                    cx,
                    ys.start / max(h, 1) * 1000.0,
                    ys.stop / max(h, 1) * 1000.0,
                    span_y / max(h, 1) * 1000.0,
                    "raster",
                )
            )

    axes_h: list[WallAxis] = []
    lbl_h, _ = ndimage.label(ndimage.binary_dilation(horiz, structure=np.ones((5, 3), dtype=bool)))
    for sl in ndimage.find_objects(lbl_h)[:400]:
        if sl is None:
            continue
        ys, xs = sl
        span_x, thick_y = xs.stop - xs.start, ys.stop - ys.start
        if span_x >= max(20, int(w * 0.03)) and thick_y <= max(35, int(h * 0.04)):
            cy = (ys.start + ys.stop) * 0.5 / max(h, 1) * 1000.0
            axes_h.append(
                WallAxis(
                    "H",
                    cy,
                    xs.start / max(w, 1) * 1000.0,
                    xs.stop / max(w, 1) * 1000.0,
                    span_x / max(w, 1) * 1000.0,
                    "raster",
                )
            )
    return wall_mask, _cluster_wall_axes(axes_v, tol=6.0), _cluster_wall_axes(axes_h, tol=6.0)


def _cluster_wall_axes(axes: list[WallAxis], tol: float = 7.0) -> list[WallAxis]:
    """Merge parallel double-wall line pairs into localized centreline WallAxis entries."""
    if not axes:
        return []
    ordered = sorted(axes, key=lambda a: a.coord)
    clusters: list[list[WallAxis]] = [[ordered[0]]]
    for a in ordered[1:]:
        if abs(a.coord - clusters[-1][-1].coord) <= tol:
            clusters[-1].append(a)
        else:
            clusters.append([a])

    merged: list[WallAxis] = []
    for cl in clusters:
        by_span = sorted(cl, key=lambda x: x.span_min)
        groups: list[list[WallAxis]] = [[by_span[0]]]
        for item in by_span[1:]:
            if item.span_min <= max(g.span_max for g in groups[-1]) + 25.0:
                groups[-1].append(item)
            else:
                groups.append([item])
        for grp in groups:
            tot_w = sum(x.strength for x in grp)
            coord = sum(x.coord * x.strength for x in grp) / max(tot_w, 1e-6)
            src: Literal["vector", "raster"] = (
                "vector" if any(x.source == "vector" for x in grp) else "raster"
            )
            merged.append(
                WallAxis(
                    orientation=grp[0].orientation,
                    coord=coord,
                    span_min=min(x.span_min for x in grp),
                    span_max=max(x.span_max for x in grp),
                    strength=tot_w,
                    source=src,
                )
            )
    return merged
