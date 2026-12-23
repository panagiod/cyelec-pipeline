"""Optional native PDF exporter using BSD-licensed WeasyPrint (zero AGPLv3 dependencies).

Guarantees true-scale BS EN ISO 216 / BS EN ISO 5457 physical paper dimensions
(A3 420x297 mm, A2 594x420 mm, A1 841x594 mm, A4 210x297 mm), 20 mm left filing
margins, 10 mm outer borders, and WeasyPrint-safe vector text halos.
"""

from __future__ import annotations

import functools
import hmac
import importlib.util
import logging
import re
import secrets
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from cyelec.assets import get_logo_svg_data_uri
from cyelec.models.electrical import ReviewFlag, ReviewSeverity
from cyelec.render.paper import (
    ISO_MARGIN_BOTTOM_MM,
    ISO_MARGIN_LEFT_MM,
    ISO_MARGIN_RIGHT_MM,
    ISO_MARGIN_TOP_MM,
    ISO_PAPERS,
)

_logger = logging.getLogger(__name__)
_THREAD_LOCAL = threading.local()

_PAPER_W_RE = re.compile(r'data-paper-w-mm="([0-9.]+)"')
_PAPER_H_RE = re.compile(r'data-paper-h-mm="([0-9.]+)"')
_ALLOWED_RASTER_DATA_URI_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
_MAX_PDF_DATA_URI_LEN = 512 * 1024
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


def get_weasyprint_font_config() -> Any:
    """Return a cached per-thread WeasyPrint ``FontConfiguration`` (avoids 17× Fontconfig scans)."""
    fc = getattr(_THREAD_LOCAL, "font_config", None)
    if fc is None:
        from weasyprint.text.fonts import FontConfiguration

        fc = FontConfiguration()
        _THREAD_LOCAL.font_config = fc
    return fc


def _validate_safe_pdf_url(url: str) -> str:
    """Validate that a PDF subresource URI is an allowlisted raster data URI or built-in logo.

    Blocks all ``http://``, ``https://``, ``file://``, relative filesystem paths, and
    untrusted ``data:image/svg+xml`` URIs to prevent SSRF and local file exfiltration.
    """
    cleaned = url.strip()
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "data":
        raise ValueError(
            f"Blocked external/local URL scheme '{parsed.scheme or 'relative'}' in PDF renderer."
        )
    if len(cleaned) > _MAX_PDF_DATA_URI_LEN:
        raise ValueError("Blocked oversized data URI in PDF renderer.")

    builtin_logo = get_logo_svg_data_uri()
    is_allowed_raster = _ALLOWED_RASTER_DATA_URI_RE.fullmatch(cleaned) is not None
    is_builtin_logo = hmac.compare_digest(cleaned, builtin_logo)
    if not (is_allowed_raster or is_builtin_logo):
        raise ValueError("Blocked non-allowlisted data URI in PDF renderer.")
    return cleaned


def _lookup_trusted_svg(url: str, trusted_svg_map: dict[str, bytes] | None) -> bytes | None:
    if not trusted_svg_map:
        return None
    for token_uri, raw_bytes in trusted_svg_map.items():
        if hmac.compare_digest(url, token_uri):
            return raw_bytes
    return None


@functools.lru_cache(maxsize=2)
def _get_safe_url_fetcher_cls(url_fetcher_cls: type[Any], base_fetch: Any, resp_cls: Any) -> Any:
    def _safe_fetch(self: Any, url: str, headers: dict[str, str] | None = None) -> Any:
        svg_bytes = _lookup_trusted_svg(url, getattr(self, "_trusted_svg_map", None))
        if svg_bytes is not None and resp_cls is not None:
            return resp_cls(
                url,
                body=svg_bytes,
                headers={"Content-Type": "image/svg+xml; charset=utf-8"},
                status=200,
            )
        return base_fetch(self, _validate_safe_pdf_url(url), headers=headers)

    return type("_SafeURLFetcher", (url_fetcher_cls,), {"fetch": _safe_fetch})


def _build_safe_weasyprint_url_fetcher(
    trusted_svg_map: dict[str, bytes] | None = None,
) -> Any:
    """Build a WeasyPrint 70+ ``URLFetcher`` (or pre-70 callable) enforcing data-URI allowlist."""
    import weasyprint

    url_fetcher_cls: Any = getattr(weasyprint, "URLFetcher", None)
    base_fetch: Any = (
        getattr(url_fetcher_cls, "fetch", None) if isinstance(url_fetcher_cls, type) else None
    )
    if isinstance(url_fetcher_cls, type) and callable(base_fetch):
        from weasyprint.urls import URLFetcherResponse

        safe_cls = _get_safe_url_fetcher_cls(url_fetcher_cls, base_fetch, URLFetcherResponse)
        inst = safe_cls(
            allowed_protocols=("data",),
            allow_redirects=False,
            fail_on_errors=False,
        )
        inst._trusted_svg_map = trusted_svg_map
        return inst

    default_fetcher: Any = getattr(weasyprint, "default_url_fetcher", None)
    if not callable(default_fetcher):
        raise RuntimeError("WeasyPrint URLFetcher interface unavailable.")

    def _legacy_safe_fetcher(
        url: str,
        timeout: int = 10,
        ssl_context: Any = None,
    ) -> dict[str, Any]:
        svg_bytes = _lookup_trusted_svg(url, trusted_svg_map)
        if svg_bytes is not None:
            return {"string": svg_bytes, "mime_type": "image/svg+xml", "encoding": "utf-8"}
        cleaned = _validate_safe_pdf_url(url)
        result: dict[str, Any] = default_fetcher(
            cleaned,
            timeout=timeout,
            ssl_context=ssl_context,
        )
        return result

    return _legacy_safe_fetcher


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


def _prepare_svg_for_weasyprint(svg_content: str, *, add_text_halos: bool = True) -> str:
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
    if not add_text_halos:
        return cleaned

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


def _ensure_svg_xmlns(svg_body: str) -> bytes:
    """Ensure root <svg> declares XML namespace required by strict C expat XML parser."""
    head = svg_body[:400]
    if "xmlns=" not in head and "<svg" in head:
        svg_body = svg_body.replace("<svg", '<svg xmlns="http://www.w3.org/2000/svg"', 1)
    return svg_body.encode("utf-8")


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
        import weasyprint

        html_content = html_path.read_text(encoding="utf-8")
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(
            string=html_content,
            url_fetcher=_build_safe_weasyprint_url_fetcher(),
        ).write_pdf(str(pdf_path), font_config=get_weasyprint_font_config())
        return pdf_path, None
    except Exception as exc:  # pragma: no cover - system Cairo/Pango library absence
        _logger.warning("WeasyPrint HTML-to-PDF export failed for '%s': %s", pdf_path.name, exc)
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
    add_text_halos: bool = True,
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
    from cyelec.rust_accel import get_pdf

    rust_pdf = get_pdf()
    if rust_pdf is not None:
        try:
            raw_svg = svg_path.read_text(encoding="utf-8")
            embedded_mm = _extract_svg_paper_mm(raw_svg)
            if embedded_mm is not None:
                pw_mm, ph_mm = embedded_mm
                ml, mt, mr, mb = 0.0, 0.0, 0.0, 0.0
            else:
                pw_mm, ph_mm = _parse_page_size_mm(page_size)
                ml = ISO_MARGIN_LEFT_MM
                mt = ISO_MARGIN_TOP_MM
                mr = ISO_MARGIN_RIGHT_MM
                mb = ISO_MARGIN_BOTTOM_MM
            pdf_bytes: bytes = rust_pdf.svg_to_pdf_bytes(
                raw_svg, pw_mm, ph_mm, ml, mt, mr, mb, add_text_halos
            )
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(pdf_bytes)
            return pdf_path, None
        except Exception as exc:
            _logger.warning(
                "Rust svg2pdf failed for '%s' (%s); falling back to WeasyPrint.",
                pdf_path.name,
                exc,
            )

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
        svg_bytes = _ensure_svg_xmlns(
            _prepare_svg_for_weasyprint(raw_svg, add_text_halos=add_text_halos)
        )
        sheet_uri = f"data:image/svg+xml;charset=utf-8,cyelec-sheet-{secrets.token_hex(12)}"

        if embedded_mm is not None:
            pw_mm, ph_mm = embedded_mm
            html_doc = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
                f"<style>@page {{ size: {pw_mm:g}mm {ph_mm:g}mm; margin: 0; }} "
                f"html,body {{ margin:0; padding:0; width:{pw_mm:g}mm; height:{ph_mm:g}mm; "
                "background:#fff; overflow:hidden; } "
                f"img {{ width:{pw_mm:g}mm; height:{ph_mm:g}mm; display:block; }}</style>"
                f"</head><body><img src='{sheet_uri}'/></body></html>"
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
                f"img {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; max-width:100%; max-height:100%; "
                "object-fit:contain; display:block; }}</style>"
                f"</head><body><img src='{sheet_uri}'/></body></html>"
            )
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(
            string=html_doc,
            url_fetcher=_build_safe_weasyprint_url_fetcher({sheet_uri: svg_bytes}),
        ).write_pdf(str(pdf_path), font_config=get_weasyprint_font_config())
        return pdf_path, None
    except Exception as exc:  # pragma: no cover
        _logger.warning("WeasyPrint SVG-to-PDF export failed for '%s': %s", pdf_path.name, exc)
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

    from cyelec.rust_accel import get_pdf

    rust_pdf = get_pdf()
    if rust_pdf is not None:
        try:
            pw_mm, ph_mm = _parse_page_size_mm(page_size)
            page_specs = [
                (
                    svg,
                    pw_mm,
                    ph_mm,
                    ISO_MARGIN_LEFT_MM,
                    ISO_MARGIN_TOP_MM,
                    ISO_MARGIN_RIGHT_MM,
                    ISO_MARGIN_BOTTOM_MM,
                    True,
                )
                for svg in svg_pages
            ]
            pdf_bytes: bytes = rust_pdf.svg_pages_to_pdf_bytes(page_specs)
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            pdf_path.write_bytes(pdf_bytes)
            return pdf_path, None
        except Exception as exc:
            _logger.warning(
                "Rust multi-page svg2pdf failed for '%s' (%s); falling back to WeasyPrint.",
                pdf_path.name,
                exc,
            )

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
        nonce = secrets.token_hex(12)
        trusted_map: dict[str, bytes] = {}
        blocks: list[str] = []
        for idx, svg in enumerate(svg_pages):
            uri = f"data:image/svg+xml;charset=utf-8,cyelec-sheet-{nonce}-{idx}"
            trusted_map[uri] = _ensure_svg_xmlns(_prepare_svg_for_weasyprint(svg))
            blocks.append(f"<div class='sheet-page'><img src='{uri}'/></div>")
        html_doc = (
            "<!DOCTYPE html><html><head><meta charset='utf-8'/>"
            f"<style>@page {{ size: {pw_mm:g}mm {ph_mm:g}mm; "
            f"margin: {ISO_MARGIN_TOP_MM:g}mm {ISO_MARGIN_RIGHT_MM:g}mm "
            f"{ISO_MARGIN_BOTTOM_MM:g}mm {ISO_MARGIN_LEFT_MM:g}mm; }} "
            "html,body { margin:0; padding:0; background:#fff; } "
            f".sheet-page {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; "
            "page-break-after:always; break-after:page; overflow:hidden; } "
            ".sheet-page:last-child { page-break-after:auto; break-after:auto; } "
            f".sheet-page img {{ width:{uw_mm:g}mm; height:{uh_mm:g}mm; "
            "object-fit:contain; display:block; }}</style>"
            f"</head><body>{''.join(blocks)}</body></html>"
        )
        pdf_path.parent.mkdir(parents=True, exist_ok=True)
        weasyprint.HTML(
            string=html_doc,
            url_fetcher=_build_safe_weasyprint_url_fetcher(trusted_map),
        ).write_pdf(str(pdf_path), font_config=get_weasyprint_font_config())
        return pdf_path, None
    except Exception as exc:  # pragma: no cover
        _logger.warning("WeasyPrint multi-page PDF export failed for '%s': %s", pdf_path.name, exc)
        return None, ReviewFlag(
            code="PDF_EXPORT_SKIPPED",
            severity=ReviewSeverity.INFO,
            category="governance",
            message=f"WeasyPrint multi-page drawing PDF unavailable ({exc}).",
            requires_etek_signoff=False,
        )


# ---------------------------------------------------------------------------------------------
# Bounded parallel batch export (P2-R6)
# ---------------------------------------------------------------------------------------------

# Snapshot of the hardening hooks at import time: if a caller/test monkeypatches any of them the
# parallel path is bypassed, because child processes would not inherit the patched callables.
_PARALLEL_SAFE_HOOKS: dict[str, Any] = {}
_PDF_POOL_STATE: dict[str, Any] = {"pool": None, "workers": 0, "atexit": False}
_PDF_POOL_LOCK = threading.Lock()


def _snapshot_parallel_hooks() -> None:
    mod = globals()
    for name in (
        "export_svg_sheet_to_pdf",
        "_validate_safe_pdf_url",
        "_build_safe_weasyprint_url_fetcher",
        "_prepare_svg_for_weasyprint",
    ):
        _PARALLEL_SAFE_HOOKS[name] = mod[name]


def pdf_export_workers() -> int:
    """Return the WeasyPrint process-pool size (``CYELEC_PDF_WORKERS``, default ``min(2, cpu)``).

    ``0`` or ``1`` disables parallel export (sequential in-process rendering).
    """
    import os

    raw = os.environ.get("CYELEC_PDF_WORKERS", "").strip()
    if raw.isdigit():
        return max(0, min(8, int(raw)))
    return max(1, min(2, os.cpu_count() or 1))


def _hooks_untouched() -> bool:
    mod = globals()
    return all(mod[name] is fn for name, fn in _PARALLEL_SAFE_HOOKS.items())


def _get_pdf_pool(workers: int) -> Any:
    """Lazily create (or resize) the shared ``spawn`` process pool.

    ``spawn`` (not ``fork``) keeps children safe inside multi-threaded Uvicorn workers; the pool
    is reused across requests so WeasyPrint/Pango import cost is paid once per child.
    """
    import atexit
    import multiprocessing
    from concurrent.futures import ProcessPoolExecutor

    with _PDF_POOL_LOCK:
        pool = _PDF_POOL_STATE["pool"]
        if pool is None or workers != _PDF_POOL_STATE["workers"]:
            if pool is not None:
                pool.shutdown(wait=False, cancel_futures=True)
            pool = ProcessPoolExecutor(
                max_workers=workers, mp_context=multiprocessing.get_context("spawn")
            )
            _PDF_POOL_STATE.update(pool=pool, workers=workers)
            if not _PDF_POOL_STATE["atexit"]:
                atexit.register(_reset_pdf_pool)
                _PDF_POOL_STATE["atexit"] = True
        return pool


def _reset_pdf_pool() -> None:
    with _PDF_POOL_LOCK:
        pool = _PDF_POOL_STATE["pool"]
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)
        _PDF_POOL_STATE.update(pool=None, workers=0)


def _pdf_sheet_job(
    svg_path: str, pdf_path: str, page_size: str, add_text_halos: bool
) -> str | None:
    """Child-process entry point (top-level so it pickles under ``spawn``)."""
    out, _flag = export_svg_sheet_to_pdf(
        Path(svg_path), Path(pdf_path), page_size=page_size, add_text_halos=add_text_halos
    )
    return None if out is None else str(out)


def _html_to_pdf_job(html_path: str, pdf_path: str, pdf_forms: bool) -> str | None:
    """Child-process entry point for parallel HTML/AcroForm WeasyPrint compilation."""
    if not is_weasyprint_available():
        return None
    if not pdf_forms:
        out, _flag = export_html_to_pdf(Path(html_path), Path(pdf_path))
        return None if out is None else str(out)
    try:
        import weasyprint

        html_str = Path(html_path).read_text(encoding="utf-8")
        out_p = Path(pdf_path)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        doc: Any = weasyprint.HTML(
            string=html_str, url_fetcher=_build_safe_weasyprint_url_fetcher()
        )
        pdf_bytes: bytes = doc.write_pdf(
            pdf_forms=True,
            font_config=get_weasyprint_font_config(),
        )
        out_p.write_bytes(pdf_bytes)
        return str(out_p)
    except Exception:
        _logger.warning("Failed to compile AcroForm PDF '%s'.", pdf_path, exc_info=True)
        return None


def export_html_files_to_pdf_batch(
    jobs: list[tuple[Path, Path, bool]],
    *,
    html_exporter: Any = None,
) -> list[Path | None]:
    """Render independent HTML / AcroForm HTML files to PDF concurrently via spawned pool."""
    import os

    if not jobs:
        return []
    exporter = html_exporter or export_html_to_pdf
    workers = min(pdf_export_workers(), len(jobs))
    nested_xdist = bool(os.environ.get("PYTEST_XDIST_WORKER")) and not os.environ.get(
        "CYELEC_PDF_WORKERS", ""
    ).strip()
    parallel = (
        workers >= 2
        and not nested_xdist
        and exporter is _ORIG_EXPORT_HTML_TO_PDF
        and _hooks_untouched()
        and is_weasyprint_available()
    )
    results: list[Path | None] = [None] * len(jobs)
    pending = list(range(len(jobs)))
    if parallel:
        try:
            pool = _get_pdf_pool(workers)
            futs = [
                (i, pool.submit(_html_to_pdf_job, str(h), str(p), forms))
                for i, (h, p, forms) in enumerate(jobs)
            ]
            for i, fut in futs:
                out = fut.result()
                results[i] = None if out is None else Path(out)
            pending = []
        except Exception as exc:
            _logger.warning("Parallel HTML PDF batch failed (%s); falling back sequentially.", exc)
            _reset_pdf_pool()
            pending = [i for i in range(len(jobs)) if results[i] is None]
    for i in pending:
        h, p, forms = jobs[i]
        if not forms:
            out_p, _flag = exporter(h, p)
            results[i] = out_p
        else:
            res = _html_to_pdf_job(str(h), str(p), True)
            results[i] = None if res is None else Path(res)
    return results


def export_svg_sheets_to_pdf_batch(
    jobs: list[tuple[Path, Path, str] | tuple[Path, Path, str, bool]],
    *,
    add_text_halos: bool = True,
    sheet_exporter: Any = None,
) -> list[Path | None]:
    """Render many SVG sheets to PDF, in parallel when safe; results keep ``jobs`` order.

    ``sheet_exporter`` is the caller's (possibly monkeypatched) ``export_svg_sheet_to_pdf``
    reference. Parallel child-process rendering is used only when that reference and every
    hardening hook are the unpatched originals, there are >= 2 jobs, WeasyPrint is installed and
    ``pdf_export_workers() >= 2``; otherwise jobs run sequentially in-process (exact legacy path).
    Any pool failure transparently falls back to sequential rendering for the remaining jobs.
    """
    from concurrent.futures import ThreadPoolExecutor

    from cyelec.rust_accel import get_pdf

    norm_jobs: list[tuple[Path, Path, str, bool]] = [
        (j[0], j[1], j[2], j[3]) if len(j) == 4 else (j[0], j[1], j[2], add_text_halos)
        for j in jobs
    ]

    exporter = sheet_exporter or export_svg_sheet_to_pdf
    workers = min(pdf_export_workers(), len(norm_jobs))
    if (
        workers >= 2
        and exporter is _ORIG_EXPORT_SVG_SHEET_TO_PDF
        and _hooks_untouched()
        and get_pdf() is not None
    ):
        # Rust cyelec-pdf releases the Python GIL, so a thread pool scales cleanly
        # with zero subprocess spawn cost.
        rust_workers = max(workers, min(4, len(norm_jobs)))
        with ThreadPoolExecutor(max_workers=rust_workers) as tpool:
            tfuts = [
                tpool.submit(exporter, s, p, page_size=pg, add_text_halos=halo)
                for s, p, pg, halo in norm_jobs
            ]
            return [fut.result()[0] for fut in tfuts]

    parallel = (
        workers >= 2
        and exporter is _PARALLEL_SAFE_HOOKS.get("export_svg_sheet_to_pdf")
        and _hooks_untouched()
        and is_weasyprint_available()
    )
    results: list[Path | None] = [None] * len(norm_jobs)
    pending = list(range(len(norm_jobs)))
    if parallel:
        try:
            pool = _get_pdf_pool(workers)
            futs = [
                (i, pool.submit(_pdf_sheet_job, str(s), str(p), pg, halo))
                for i, (s, p, pg, halo) in enumerate(norm_jobs)
            ]
            for i, fut in futs:
                out = fut.result()
                results[i] = None if out is None else Path(out)
            pending = []
        except Exception as exc:
            _logger.warning("Parallel PDF export failed (%s); falling back to sequential.", exc)
            _reset_pdf_pool()
            pending = [i for i in range(len(norm_jobs)) if results[i] is None]
    for i in pending:
        s, p, pg, halo = norm_jobs[i]
        out, _flag = exporter(s, p, page_size=pg, add_text_halos=halo)
        results[i] = out
    return results


_ORIG_EXPORT_HTML_TO_PDF = export_html_to_pdf
_ORIG_EXPORT_SVG_SHEET_TO_PDF = export_svg_sheet_to_pdf
_snapshot_parallel_hooks()
