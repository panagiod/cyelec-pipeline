"""Optional native PDF exporter using BSD-licensed WeasyPrint (zero AGPLv3 dependencies).

Guarantees true-scale BS EN ISO 216 / BS EN ISO 5457 physical paper dimensions
(A3 420x297 mm, A2 594x420 mm, A1 841x594 mm, A4 210x297 mm), 20 mm left filing
margins, 10 mm outer borders, and WeasyPrint-safe vector text halos.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path

from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.render.paper import (
    ISO_MARGIN_BOTTOM_MM,
    ISO_MARGIN_LEFT_MM,
    ISO_MARGIN_RIGHT_MM,
    ISO_MARGIN_TOP_MM,
    ISO_PAPERS,
)

_PAPER_W_RE = re.compile(r'data-paper-w-mm="([0-9.]+)"')
_PAPER_H_RE = re.compile(r'data-paper-h-mm="([0-9.]+)"')
_PAINT_ORDER_CSS_RE = re.compile(
    r"paint-order\s*:\s*stroke\s*;\s*stroke\s*:\s*#ffffff\s*;"
    r"\s*stroke-width\s*:\s*[0-9.]+px\s*;\s*stroke-linejoin\s*:\s*round\s*;",
    re.IGNORECASE,
)
_HALO_TEXT_RE = re.compile(
    r'(<text\b[^>]*\bclass="([^"]*\b(?:room-lbl|room-area|dev-tag)\b[^"]*)"[^>]*>)'
    r"(.*?)</text>",
    re.DOTALL,
)


def is_weasyprint_available() -> bool:
    """Return True if optional BSD-licensed weasyprint package is importable."""
    return importlib.util.find_spec("weasyprint") is not None


def _extract_svg_paper_mm(svg_content: str) -> tuple[float, float] | None:
    """Read embedded exact ISO paper size (mm) from root <svg data-paper-*-mm> attributes."""
    mw = _PAPER_W_RE.search(svg_content[:1200])
    mh = _PAPER_H_RE.search(svg_content[:1200])
    if mw and mh:
        try:
            return float(mw.group(1)), float(mh.group(1))
        except ValueError:
            return None
    return None


def _parse_page_size_mm(page_size: str) -> tuple[float, float]:
    """Resolve CSS page_size string ('A3 landscape', 'A2 landscape', '420mm 297mm') to (w, h) mm."""
    upper = page_size.strip().upper()
    for code, fmt in ISO_PAPERS.items():
        if upper.startswith(code):
            if "PORTRAIT" in upper:
                return fmt.height_mm, fmt.width_mm
            return fmt.width_mm, fmt.height_mm
    m = re.match(r"([0-9.]+)\s*MM\s+([0-9.]+)\s*MM", upper)
    if m:
        return float(m.group(1)), float(m.group(2))
    return 420.0, 297.0


def _prepare_svg_for_weasyprint(svg_content: str) -> str:
    """Strip XML prolog & convert CSS paint-order halos to WeasyPrint-safe two-pass SVG halos.

    WeasyPrint ignores CSS ``paint-order: stroke`` and paints the white halo stroke
    ON TOP of dark text fill, turning small room labels and circuit tags into blank
    white blobs. Emitting a background stroke-only ``<text>`` directly behind the
    crisp filled foreground ``<text>`` produces razor-sharp vector text with a clean
    white knockout halo in every PDF viewer and physical printer.
    """
    cleaned = svg_content
    if cleaned.lstrip().startswith("<?xml"):
        cleaned = cleaned.split("?>", 1)[1].lstrip()

    if "paint-order" not in cleaned:
        return cleaned

    cleaned = _PAINT_ORDER_CSS_RE.sub("", cleaned)

    def _dup_with_halo(match: re.Match[str]) -> str:
        open_tag, cls_attr, inner = match.group(1), match.group(2), match.group(3)
        sw = "2.3" if "dev-tag" in cls_attr else "2.0"
        halo_open = (
            open_tag[:-1]
            + f' fill="none" stroke="#ffffff" stroke-width="{sw}" stroke-linejoin="round">'
        )
        fg_open = open_tag[:-1] + ' stroke="none">'
        return f"{halo_open}{inner}</text>\n  {fg_open}{inner}</text>"

    return _HALO_TEXT_RE.sub(_dup_with_halo, cleaned)


def export_html_to_pdf(
    html_path: Path,
    pdf_path: Path,
) -> tuple[Path | None, ReviewFlag | None]:
    """Render a print-ready HTML report to PDF using optional WeasyPrint, gracefully skipping."""
    if not is_weasyprint_available():
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=(
                f"Optional WeasyPrint PDF extra not installed; skipped '{pdf_path.name}'. "
                "Install `pip install 'cyelec-pipeline[pdf]'` or print HTML to PDF."
            ),
            requires_etek_signoff=False,
        )

    try:
        import weasyprint  # type: ignore[import-untyped]

        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(filename=str(html_path)).write_pdf(str(pdf_path))
        return pdf_path, None
    except Exception as exc:  # pragma: no cover - system Cairo/Pango library absence
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=f"WeasyPrint PDF rendering unavailable ({exc}); use A4 HTML print export.",
            requires_etek_signoff=False,
        )


def export_svg_sheet_to_pdf(
    svg_path: Path,
    pdf_path: Path,
    *,
    page_size: str = "A3 landscape",
) -> tuple[Path | None, ReviewFlag | None]:
    """Render a vector drawing SVG onto an exact ISO 216 / ISO 5457 PDF sheet.

    - True-scale floorplan SVGs carrying ``data-paper-w-mm`` & ``data-paper-h-mm``
      already embed the exact BS EN ISO 5457 frame (20 mm left filing margin, 10 mm
      outer borders) and are placed 1:1 with ``margin: 0`` so metric scales (1:50 /
      1:100 / 1:200) measure exact to ±0.05 mm on printed paper.
    - Schematic & detail SVGs without embedded paper edges receive ISO 5457 page
      margins (20 mm left filing margin, 10 mm top/right/bottom) and fit cleanly
      inside the usable printable area.
    """
    if not is_weasyprint_available():
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=(f"Optional WeasyPrint PDF extra not installed; skipped '{pdf_path.name}'."),
            requires_etek_signoff=False,
        )
    try:
        import weasyprint

        raw_svg = svg_path.read_text(encoding="utf-8")
        embedded_mm = _extract_svg_paper_mm(raw_svg)
        svg_body = _prepare_svg_for_weasyprint(raw_svg)

        if embedded_mm is not None:
            pw_mm, ph_mm = embedded_mm
            html_doc = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                f"<style>@page {{ size: {pw_mm:g}mm {ph_mm:g}mm; margin: 0; }} "
                f"html,body {{ margin:0; padding:0; width:{pw_mm:g}mm; height:{ph_mm:g}mm; "
                "background:#fff; overflow:hidden; } "
                f"svg {{ width:{pw_mm:g}mm; height:{ph_mm:g}mm; display:block; }}</style>"
                f"</head><body>{svg_body}</body></html>"
            )
        else:
            pw_mm, ph_mm = _parse_page_size_mm(page_size)
            uw_mm = pw_mm - ISO_MARGIN_LEFT_MM - ISO_MARGIN_RIGHT_MM
            uh_mm = ph_mm - ISO_MARGIN_TOP_MM - ISO_MARGIN_BOTTOM_MM
            html_doc = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                f"<style>@page {{ size: {pw_mm:g}mm {ph_mm:g}mm; "
                f"margin: {ISO_MARGIN_TOP_MM:g}mm {ISO_MARGIN_RIGHT_MM:g}mm "
                f"{ISO_MARGIN_BOTTOM_MM:g}mm {ISO_MARGIN_LEFT_MM:g}mm; }} "
                f"html,body {{ margin:0; padding:0; width:{uw_mm:g}mm; height:{uh_mm:g}mm; "
                "background:#fff; } "
                f"svg {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; max-width:100%; max-height:100%; "
                "display:block; }}</style>"
                f"</head><body>{svg_body}</body></html>"
            )
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(string=html_doc).write_pdf(str(pdf_path))
        return pdf_path, None
    except Exception as exc:  # pragma: no cover
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=f"WeasyPrint drawing PDF unavailable ({exc}); use vector SVG/DXF output.",
            requires_etek_signoff=False,
        )


def export_svg_pages_to_pdf(
    svg_pages: list[str],
    pdf_path: Path,
    *,
    page_size: str = "A3 landscape",
) -> tuple[Path | None, ReviewFlag | None]:
    """Render multiple vector SVG sheets into a multi-page ISO 5457 PDF (1 sheet per page)."""
    if not svg_pages:
        return None, None
    if not is_weasyprint_available():
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=(f"Optional WeasyPrint PDF extra not installed; skipped '{pdf_path.name}'."),
            requires_etek_signoff=False,
        )
    try:
        import weasyprint

        pw_mm, ph_mm = _parse_page_size_mm(page_size)
        uw_mm = pw_mm - ISO_MARGIN_LEFT_MM - ISO_MARGIN_RIGHT_MM
        uh_mm = ph_mm - ISO_MARGIN_TOP_MM - ISO_MARGIN_BOTTOM_MM
        blocks = [
            f'<div class="sheet-page">{_prepare_svg_for_weasyprint(svg)}</div>'
            for svg in svg_pages
        ]
        html_doc = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
            f"<style>@page {{ size: {pw_mm:g}mm {ph_mm:g}mm; "
            f"margin: {ISO_MARGIN_TOP_MM:g}mm {ISO_MARGIN_RIGHT_MM:g}mm "
            f"{ISO_MARGIN_BOTTOM_MM:g}mm {ISO_MARGIN_LEFT_MM:g}mm; }} "
            "html,body { margin:0; padding:0; background:#fff; } "
            f".sheet-page {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; "
            "page-break-after:always; break-after:page; overflow:hidden; } "
            ".sheet-page:last-child { page-break-after:auto; break-after:auto; } "
            f".sheet-page svg {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; display:block; }}</style>"
            f"</head><body>{''.join(blocks)}</body></html>"
        )
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(string=html_doc).write_pdf(str(pdf_path))
        return pdf_path, None
    except Exception as exc:  # pragma: no cover
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=f"WeasyPrint multi-page drawing PDF unavailable ({exc}).",
            requires_etek_signoff=False,
        )
