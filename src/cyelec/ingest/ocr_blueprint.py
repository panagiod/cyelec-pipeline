"""Bilingual EN+EL OCR + Wall-First Polygonal Room Detector & Source-Plan Cross-Checker.

Combines:
1. Isolated `tesseract` (`eng+ell`) subprocess OCR with multi-scale + 2x2 tiled chamber passes
2. Wall-first structural segmentation (`blueprint_cv.py`) that isolates 10cm partitions, 25cm walls,
   sliding glass doors, doorways, diagonal veranda hatches, and stair treads
3. Orthogonal open-plan room subdivision & double-height void exclusion (`OPEN DOWN`)
4. Quantitative cross-check of extracted rooms against the source architectural blueprint footprint
"""

from __future__ import annotations

import contextlib
import io
import os
import queue
import re
import select
import shutil
import struct
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field
from scipy import ndimage

from cyelec.ingest.blueprint_cv import (
    FloorCrossCheck,
    OcrRoomLabel,
    UnassignedChamber,
    WallSegmentationResult,
    build_floor_cross_check,
    extract_printed_max_span_m,
    mask_to_orthogonal_polygon,
    orthogonal_partition_chamber,
    segment_blueprint_walls_and_chambers,
)
from cyelec.ingest.pdf_pdfium_extract import PDFIUM_LOCK, bounded_pdfium_scale
from cyelec.ingest.room_classifier import classify_room_label
from cyelec.models.building import RoomType
from cyelec.standards_loader import load_standards, normalize_label
from cyelec.subprocess_sandbox import make_rlimit_preexec, sanitized_subprocess_env
from cyelec.text_clean import clean_utf8_text

_SCALE_RE = re.compile(r"(?:scale|κλιμακα)?\s*1\s*[:/]\s*(50|75|100|150|200)\b", re.IGNORECASE)
_NON_ROOM_TOKENS = frozenset(
    {
        "up",
        "down",
        "dn",
        "ventilation",
        "green",
        "infinity",
        "edge",
        "tv",
        "plan",
        "plans",
        "ground",
        "first",
        "second",
        "basement",
        "scale",
        "section",
        "elevation",
        "roof",
        "north",
        "south",
        "east",
        "west",
        "level",
    }
)
_VOID_KEYWORDS = ("open down", "open to below", "void", "atrium", "κενο", "αιθριο")
_POOL_KEYWORDS = ("swimming", "infinity edge", "πισινα")
_SEMIOPEN_KEYWORDS = (
    "garage",
    "carport",
    "γκαραζ",
    "bbq",
    "b q",
    "bq",
    "veranda",
    "terrace",
    "porch",
    "patio",
    "balcony",
    "pergola",
    "βεραντα",
)

_OCR_TYPO_FIXES: tuple[tuple[str, str], ...] = (
    ("ΛΗΧΑΝΟΛΟΓΙΚΑ", "ΜΗΧΑΝΟΛΟΓΙΚΑ"),
    ("ΜΗΧΑΝΟΛΟΓΙΚΑ", "ΜΗΧΑΝΟΛΟΓΙΚΑ"),
    ("ΚΕΛΑΡΙ", "ΚΕΛΛΑΡΙ"),
)


class AutoDetectedRoom(BaseModel):
    """Single room detected on a scanned blueprint page (exact orthogonal polygon + bbox)."""

    model_config = ConfigDict(extra="forbid")

    label: str
    room_type: RoomType
    x0_px: float
    y0_px: float
    x1_px: float
    y1_px: float
    polygon_px: list[tuple[float, float]] = Field(default_factory=list)
    source: Literal["ocr_wall", "ocr_openplan", "ocr_semiopen", "wall_inferred", "ocr_auto"] = (
        "ocr_auto"
    )
    area_m2: float = Field(ge=0.5)
    confidence: float = Field(ge=0.0, le=1.0)


class AutoDetectedFloor(BaseModel):
    """Auto-detected floor plan metadata, calibration, wall-aligned rooms & cross-check."""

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
    doors_px: list[tuple[float, float]] = Field(default_factory=list)
    underlay_segments_px: list[tuple[float, float, float, float]] = Field(default_factory=list)
    void_polygons_px: list[list[tuple[float, float]]] = Field(default_factory=list)
    rooms: list[AutoDetectedRoom] = Field(default_factory=list)
    cross_check: FloorCrossCheck | None = None


class AutoDetectedBlueprintResponse(BaseModel):
    """Full multi-floor auto-detection & source-plan cross-check output for a scanned PDF."""

    model_config = ConfigDict(extra="forbid")

    ocr_available: bool
    detected_floors: list[AutoDetectedFloor] = Field(default_factory=list)
    overall_coverage_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    cross_check_status: Literal["pass", "review", "incomplete"] = "review"
    detected_features: list[str] = Field(default_factory=list)
    cross_check_notes: list[str] = Field(default_factory=list)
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
    env = sanitized_subprocess_env({"OMP_THREAD_LIMIT": "1"})
    try:
        proc = subprocess.run(  # nosec B603
            cmd,
            capture_output=True,
            text=True,
            env=env,
            preexec_fn=make_rlimit_preexec(
                max_as_mb=768,
                max_cpu_s=25,
                max_fsize_mb=50,
                max_nofile=128,
            ),
            timeout=22,
            check=False,
        )
        return proc.stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def _run_tesseract_stdin(
    img_bytes: bytes,
    *,
    psm: str = "11",
    tsv: bool = False,
    langs: str = "eng+ell",
) -> str | None:
    """Run Tesseract reading the encoded image from ``stdin`` (no temp-file disk round-trip).

    Returns ``None`` when the binary is missing or exits non-zero so callers can fall back.
    """
    exe = _tesseract_bin()
    if exe is None:
        return None
    cmd = [exe, "stdin", "stdout", "-l", langs, "--psm", psm]
    if tsv:
        cmd.append("tsv")
    env = sanitized_subprocess_env({"OMP_THREAD_LIMIT": "1"})
    try:
        proc = subprocess.run(  # nosec B603
            cmd,
            input=img_bytes,
            capture_output=True,
            env=env,
            preexec_fn=make_rlimit_preexec(
                max_as_mb=768,
                max_cpu_s=25,
                max_fsize_mb=50,
                max_nofile=128,
            ),
            timeout=22,
            check=False,
        )
        if proc.returncode != 0:
            return None
        return proc.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return None


# PIL modes that encode losslessly as uncompressed PBM/PGM/PPM (decoded natively by Leptonica).
_PNM_MODES = frozenset({"1", "L", "RGB"})
_WORKER_SCRIPT = Path(__file__).resolve().parent / "_tesseract_worker.py"
_REQ_HDR = struct.Struct("<IIII")
_RESP_HDR = struct.Struct("<I")


def _read_exact_fd(fd: int, n: int, timeout_s: float) -> bytes | None:
    """Read exactly ``n`` bytes from ``fd`` with a wall-clock timeout."""
    import time

    deadline = time.monotonic() + timeout_s
    buf = bytearray()
    while len(buf) < n:
        rem = deadline - time.monotonic()
        if rem <= 0:
            return None
        rlist, _, _ = select.select([fd], [], [], rem)
        if not rlist:
            return None
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


class _SandboxedTesseractWorker:
    """Single sandboxed subprocess holding a warm ``libtesseract`` LSTM instance."""

    def __init__(self, langs: str = "eng+ell") -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        if not _WORKER_SCRIPT.is_file():
            return
        env = sanitized_subprocess_env({"OMP_THREAD_LIMIT": "1"})
        try:
            proc = subprocess.Popen(  # nosec B603
                [sys.executable, str(_WORKER_SCRIPT), langs],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
            )
            if proc.stdout is None or proc.stdin is None:
                proc.kill()
                return
            ready = _read_exact_fd(proc.stdout.fileno(), _RESP_HDR.size, timeout_s=8.0)
            if ready is None or _RESP_HDR.unpack(ready)[0] != 0:
                proc.kill()
                with contextlib.suppress(Exception):
                    proc.wait(timeout=1.0)
                return
            self._proc = proc
        except (OSError, subprocess.SubprocessError):
            self._proc = None

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def ocr_tsv(self, img: Image.Image, *, psm: str = "11", timeout_s: float = 22.0) -> str | None:
        proc = self._proc
        if proc is None or proc.poll() is not None or proc.stdin is None or proc.stdout is None:
            return None
        norm = img if img.mode in ("L", "RGB") else img.convert("L")
        bpp = 1 if norm.mode == "L" else 3
        w, h = norm.size
        raw = norm.tobytes()
        if len(raw) != w * h * bpp or len(raw) > 64 * 1024 * 1024:
            return None
        try:
            proc.stdin.write(_REQ_HDR.pack(w, h, bpp, int(psm)))
            proc.stdin.write(raw)
            proc.stdin.flush()
            hdr = _read_exact_fd(proc.stdout.fileno(), _RESP_HDR.size, timeout_s=timeout_s)
            if hdr is None:
                self.close()
                return None
            (length,) = _RESP_HDR.unpack(hdr)
            if length > 32 * 1024 * 1024:
                self.close()
                return None
            payload = _read_exact_fd(proc.stdout.fileno(), length, timeout_s=timeout_s)
            if payload is None:
                self.close()
                return None
            return payload.decode("utf-8", errors="replace")
        except (OSError, ValueError):
            self.close()
            return None

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        with contextlib.suppress(Exception):
            if proc.stdin is not None:
                proc.stdin.write(_REQ_HDR.pack(0, 0, 0, 0))
                proc.stdin.flush()
                proc.stdin.close()
        with contextlib.suppress(Exception):
            proc.wait(timeout=1.0)
        if proc.poll() is None:
            with contextlib.suppress(Exception):
                proc.kill()
                proc.wait(timeout=1.0)


class _SandboxedTesseractPool:
    """Scoped pool of warm sandboxed ``libtesseract`` workers for one floorplan pass."""

    def __init__(self, max_workers: int, langs: str = "eng+ell") -> None:
        self._langs = langs
        self._q: queue.LifoQueue[_SandboxedTesseractWorker | None] = queue.LifoQueue()
        self._all: list[_SandboxedTesseractWorker] = []
        self._disabled = False
        for _ in range(max(1, max_workers)):
            self._q.put(None)

    def ocr_tsv(self, img: Image.Image, *, psm: str = "11") -> str | None:
        if self._disabled:
            return None
        slot = self._q.get()
        worker: _SandboxedTesseractWorker | None = slot
        try:
            if worker is None or not worker.alive:
                worker = _SandboxedTesseractWorker(self._langs)
                if not worker.alive:
                    self._disabled = True
                    return None
                self._all.append(worker)
            return worker.ocr_tsv(img, psm=psm)
        finally:
            self._q.put(worker if (worker is not None and worker.alive) else None)

    def close(self) -> None:
        for w in self._all:
            w.close()
        self._all.clear()


_ORIG_RUN_TESSERACT_STDIN = _run_tesseract_stdin


def _run_tesseract_pil(
    img: Image.Image,
    *,
    psm: str = "11",
    tsv: bool = True,
    warm_pool: _SandboxedTesseractPool | None = None,
) -> str:
    if tsv and warm_pool is not None and _run_tesseract_stdin is _ORIG_RUN_TESSERACT_STDIN:
        fast_out = warm_pool.ocr_tsv(img, psm=psm)
        if fast_out is not None:
            return fast_out
    if img.mode in _PNM_MODES:
        buf = io.BytesIO()
        img.save(buf, format="PPM")
        out = _run_tesseract_stdin(buf.getvalue(), psm=psm, tsv=tsv)
        if out is not None:
            return out
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tf:
        tmp_p = Path(tf.name)
    try:
        img.save(tmp_p)
        return _run_tesseract(tmp_p, psm=psm, tsv=tsv)
    finally:
        tmp_p.unlink(missing_ok=True)


_ORIG_RUN_TESSERACT_PIL = _run_tesseract_pil


_ALPHA_WORD_RE = re.compile(r"[A-Za-zΑ-Ωα-ωΆ-Ώά-ώÄÖÜäöüßÀ-ÿ]{3,}")
_PROSE_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "with",
        "from",
        "that",
        "which",
        "this",
        "have",
        "your",
        "our",
        "into",
        "will",
        "offers",
        "where",
        "just",
        "only",
        "their",
        "been",
        "are",
        "for",
        "all",
        "not",
        "you",
    }
)
_FLOOR_TEXT_ROOM_STEMS = (
    "bedroom",
    "bed 1",
    "bed 2",
    "kitchen",
    "bathroom",
    "bath",
    "living",
    "lounge",
    "dining",
    "hall",
    "corridor",
    "ensuite",
    "wc",
    "w.c",
    "toilet",
    "veranda",
    "balcony",
    "garage",
    "utility",
    "laundry",
    "store",
    "storage",
    "office",
    "study",
    "υπνοδωματ",
    "κουζιν",
    "μπανι",
    "σαλον",
    "καθιστικ",
    "βεραντ",
    "αποθηκ",
    "διαδρομ",
)


def _ocr_workers() -> int:
    """Return bounded worker count for Tesseract calls to prevent CPU thrashing.

    Override with ``CYELEC_OCR_WORKERS`` (clamped to ``1..8``); default ``min(2, cpu_count)``.
    """
    raw = os.environ.get("CYELEC_OCR_WORKERS", "").strip()
    if raw.isdigit():
        return max(1, min(8, int(raw)))
    return max(1, min(2, os.cpu_count() or 2))


def _is_readable_embedded_text(text: str) -> bool:
    """Return True if embedded PDF text is genuine human-readable text (not custom-SHX garbage)."""
    stripped = text.strip()
    if len(stripped) < 4:
        return False
    # Control chars (\x01-\x08, \x0e-\x1f) indicate broken /ToUnicode CMap subset fonts
    ctrl_cnt = sum(1 for ch in stripped if ord(ch) < 32 and ch not in ("\n", "\r", "\t"))
    if ctrl_cnt >= 2:
        return False
    non_ws = [ch for ch in stripped if not ch.isspace()]
    if not non_ws:
        return False
    weird = sum(
        1 for ch in non_ws if not ch.isalnum() and ch not in ".,:/-()[]²³'\"°+±%&|•–—’‘“”@#*!?"
    )
    if (weird / len(non_ws)) > 0.18:
        return False
    words = _ALPHA_WORD_RE.findall(stripped)
    return len(words) >= 2


def _strip_footer_noise(text: str) -> str:
    """Remove boilerplate contact/address footers that mention office floor numbers."""
    cleaned = re.sub(r"\boffice\s+\d+\s*\|[^\n]*", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"https?://\S+|www\.\S+|\S+@\S+", " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _count_room_stem_hits(norm_text: str) -> int:
    """Count distinct architectural room keywords present in normalized page text."""
    return sum(
        1 for stem in _FLOOR_TEXT_ROOM_STEMS if re.search(rf"(?:^|\b){re.escape(stem)}", norm_text)
    )


def classify_ocr_title_text(
    text: str, page_no: int
) -> tuple[
    str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None
]:
    """Classify a scanned blueprint page title string into role, floor code & detected scale."""
    cleaned = _strip_footer_noise(text)
    norm = normalize_label(cleaned)
    scale_match = _SCALE_RE.search(cleaned)
    det_scale = int(scale_match.group(1)) if scale_match else None

    # 1. Explicit non-habitable roof / site plans first
    if any(
        k in norm
        for k in (
            "roof plan",
            "roof floor plan",
            "roof garden",
            "roof layout",
            "roof framing",
            "κατοψη δωματ",
            "κατοψη στεγ",
        )
    ):
        return f"Page {page_no} (Roof Plan)", "elevation_section", "RF", det_scale
    if any(
        k in norm for k in ("site plan", "general plan", "χωροταξικ", "τοπογραφικ", "scale 1200")
    ):
        return f"Page {page_no} (Site / General Plan)", "site_plan", "SITE", det_scale

    # 2. Explicit habitable floor plan titles take priority over incidental section cut callouts
    if any(k in norm for k in ("basement", "υπογει", "untergeschoss", "sous sol")):
        return f"Page {page_no} (Basement B1)", "floor_plan", "B1", det_scale or 100
    if any(k in norm for k in ("ground floor", "ισογει", "erdgeschoss", "rez de chaussee")):
        return f"Page {page_no} (Ground Floor GF)", "floor_plan", "GF", det_scale or 100
    if any(k in norm for k in ("first floor", "1st floor", "α οροφ", "πρωτ")):
        return f"Page {page_no} (First Floor 1F)", "floor_plan", "1F", det_scale or 100
    if any(k in norm for k in ("second floor", "2nd floor", "β οροφ", "δευτερ")):
        return f"Page {page_no} (Second Floor 2F)", "floor_plan", "2F", det_scale or 100
    if any(k in norm for k in ("third floor", "3rd floor", "γ οροφ", "τριτ")):
        return f"Page {page_no} (Third Floor 3F)", "floor_plan", "3F", det_scale or 100
    if any(k in norm for k in ("fourth floor", "4th floor", "δ οροφ")):
        return f"Page {page_no} (Fourth Floor 4F)", "floor_plan", "4F", det_scale or 100
    if any(k in norm for k in ("fifth floor", "5th floor", "penthouse")):
        return f"Page {page_no} (Fifth Floor 5F)", "floor_plan", "5F", det_scale or 100
    if any(k in norm for k in ("typical floor", "mezzanine", "μεσοπατωμ")):
        return f"Page {page_no} (Typical Floor)", "floor_plan", "1F", det_scale or 100

    # 3. Elevations / sections / generic roof sheets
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

    # 4. Generic singular "floor plan" / "κατοψη" (exclude plural brochure divider "FLOOR PLANS")
    if (
        ("floor plan" in norm and "floor plans" not in norm)
        or "κατοψη" in norm
        or "grundriss" in norm
    ):
        return (
            f"Page {page_no} (Floor Plan)",
            "floor_plan",
            "GF" if page_no == 1 else f"F{page_no}",
            det_scale or 100,
        )
    return f"Page {page_no}", "unknown", "GF" if page_no == 1 else f"F{page_no}", det_scale


def _classify_embedded_page_text(
    text: str, page_no: int
) -> (
    tuple[str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None]
    | None
):
    """Classify a PDF page from its embedded PDFium text, or return None if OCR is needed."""
    if not _is_readable_embedded_text(text):
        return None
    cleaned = _strip_footer_noise(text)
    norm = normalize_label(cleaned)
    words = _ALPHA_WORD_RE.findall(norm)
    stop_cnt = sum(1 for w in words if w in _PROSE_STOPWORDS)
    room_hits = _count_room_stem_hits(norm)

    # Brochure section divider ("FLOOR PLANS") or short cover headline with zero rooms
    if "floor plans" in norm and len(words) < 18 and room_hits == 0:
        return (f"Page {page_no} (Section Divider)", "unknown", f"F{page_no}", None)
    # Building specifications, disclaimers, council forms, marketing brochure copy
    if any(
        k in norm
        for k in (
            "building specifications",
            "disclaimer",
            "material key",
            "copyright authority",
            "folio plan",
            "recorder of titles",
            "project facts",
        )
    ):
        return (f"Page {page_no} (Specs / Notes)", "unknown", f"F{page_no}", None)
    if (stop_cnt >= 6 and room_hits < 3) or (
        stop_cnt >= 8 and "floor plan" not in norm and "κατοψη" not in norm
    ):
        return (f"Page {page_no} (Document Text)", "unknown", f"F{page_no}", None)

    title_res = classify_ocr_title_text(cleaned, page_no)
    if title_res[1] != "unknown":
        return title_res

    # Floor plans with rich embedded room labels (even without a literal "FLOOR PLAN" title)
    if room_hits >= 3:
        scale_m = _SCALE_RE.search(cleaned)
        det_sc = int(scale_m.group(1)) if scale_m else 100
        fl_code = "GF" if page_no == 1 else f"F{page_no}"
        return (f"Page {page_no} (Floor Plan)", "floor_plan", fl_code, det_sc)

    # Multi-unit brochure floor sheets with flat area schedules (e.g. "FLAT NO. BEDROOMS ... m2")
    if "flat no" in norm and ("indoor area" in norm or "veranda" in norm or "bedroom" in norm):
        return (f"Page {page_no} (Apartment Floor)", "floor_plan", f"F{page_no}", 100)

    # Publisher CAD floor-plan pages without explicit title text
    if "gspublisherversion" in norm and "roof" not in norm:
        return (f"Page {page_no} (Floor Plan)", "floor_plan", f"F{page_no}", 100)

    return (f"Page {page_no}", "unknown", "GF" if page_no == 1 else f"F{page_no}", None)


def ocr_classify_scanned_pages(
    pdf_path: Path, page_count: int, *, max_pages: int = 60
) -> dict[
    int,
    tuple[str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None],
]:
    """Classify scanned PDF pages via fast embedded text pre-pass + bounded title-band OCR."""
    import pypdfium2 as pdfium

    limit = min(page_count, max_pages)
    results: dict[
        int,
        tuple[
            str, Literal["floor_plan", "site_plan", "elevation_section", "unknown"], str, int | None
        ],
    ] = {}
    ocr_needed_indices: list[int] = []

    with tempfile.TemporaryDirectory(prefix="cyelec_ocr_titles_") as td:
        tasks: list[tuple[int, Path, Path, Path]] = []
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(str(pdf_path))
            try:
                # Phase 1: Instant embedded text scan across up to 60 pages (<0.15s total)
                for idx in range(limit):
                    pg = doc[idx]
                    try:
                        tp = pg.get_textpage()
                        try:
                            emb_txt = clean_utf8_text(tp.get_text_range())
                        finally:
                            tp.close()
                    finally:
                        pg.close()
                    emb_res = _classify_embedded_page_text(emb_txt, idx + 1)
                    if emb_res is not None:
                        results[idx + 1] = emb_res
                    else:
                        ocr_needed_indices.append(idx)

                # If embedded text already located >=1 real floor plan page, skip slow OCR on covers
                has_emb_floors = any(role == "floor_plan" for _, role, _, _ in results.values())
                if has_emb_floors or not ocr_needed_indices or not is_ocr_available():
                    return results

                # Single-page raster PDF: avoid title-OCR latency and treat page 1 directly
                if page_count == 1:
                    results[1] = ("Page 1 (Floor Plan)", "floor_plan", "GF", 100)
                    return results

                # Phase 2a: Render title bands under PDFIUM_LOCK, then release lock before OCR
                ocr_subset = ocr_needed_indices[:16]
                for idx in ocr_subset:
                    pg = doc[idx]
                    try:
                        w_pt, h_pt = pg.get_size()
                        scale = bounded_pdfium_scale(
                            w_pt,
                            h_pt,
                            target_max_dim_px=2200.0,
                            max_scale=1.6,
                            min_scale=0.1,
                        )
                        bmp = pg.render(scale=scale)
                        try:
                            img = bmp.to_pil().convert("L")
                        finally:
                            bmp.close()
                    finally:
                        pg.close()
                    w, h = img.size
                    raw_bot = img.crop((0, int(h * 0.78), int(w * 0.62), int(h * 0.98)))
                    raw_right = img.crop((int(w * 0.72), int(h * 0.45), w, h))
                    p_lo, p_hi = img.getextrema()
                    if (int(p_hi) - int(p_lo)) < 10:
                        results[idx + 1] = (
                            f"Page {idx + 1}",
                            "unknown",
                            "GF" if idx == 0 else f"F{idx + 1}",
                            None,
                        )
                        continue
                    bot_band = ImageOps.autocontrast(raw_bot)
                    right_band = ImageOps.autocontrast(raw_right)
                    # Compact full-sheet thumbnail for 90°/270° rotated scan fallback
                    rot_scale = min(1.0, 1200.0 / max(float(w), float(h), 1.0))
                    small_full = (
                        img.resize(
                            (max(1, int(w * rot_scale)), max(1, int(h * rot_scale))),
                            Image.Resampling.BICUBIC,
                        )
                        if rot_scale < 0.99
                        else img
                    )
                    bp = Path(td) / f"title_{idx + 1}.png"
                    rp = Path(td) / f"title_r_{idx + 1}.png"
                    fp = Path(td) / f"full_{idx + 1}.png"
                    bot_band.save(bp)
                    right_band.save(rp)
                    ImageOps.autocontrast(small_full).save(fp)
                    tasks.append((idx + 1, bp, rp, fp))
            finally:
                doc.close()

        # Phase 2b: Bounded Tesseract title-band OCR outside PDFIUM_LOCK
        def _worker(
            item: tuple[int, Path, Path, Path],
        ) -> tuple[
            int,
            tuple[
                str,
                Literal["floor_plan", "site_plan", "elevation_section", "unknown"],
                str,
                int | None,
            ],
        ]:
            pno, bot_p, right_p, full_p = item
            txt = _run_tesseract(bot_p, psm="11", tsv=False)
            res = classify_ocr_title_text(txt, pno)
            if res[1] != "unknown":
                return pno, res
            txt_r = _run_tesseract(right_p, psm="11", tsv=False)
            res_r = classify_ocr_title_text(txt_r, pno)
            if res_r[1] != "unknown":
                return pno, res_r
            # Fallback for 90° CW / 90° CCW rotated scans (common in Cyprus A3 PDFs)
            with Image.open(full_p) as f_im:
                for rot_deg in (90, 270):
                    rot_txt = _run_tesseract_pil(
                        f_im.rotate(rot_deg, expand=True), psm="11", tsv=False
                    )
                    rot_res = classify_ocr_title_text(rot_txt, pno)
                    if rot_res[1] != "unknown":
                        return pno, rot_res
            return pno, res

        if tasks:
            with ThreadPoolExecutor(
                max_workers=min(_ocr_workers(), max(1, len(tasks)))
            ) as pool:
                results.update(pool.map(_worker, tasks))
    return results


_VALID_SHORT_ROOM_TOKENS = frozenset({"WC", "W.C", "BBQ", "B/Q", "TV", "AC", "DB", "NO"})


def _clean_room_label(raw: str, room_type: RoomType) -> str:
    """Sanitize OCR punctuation/noise artifacts into crisp engineering room labels."""
    strip_chars = "«»\"'`‘’“”.,;:-_()[]{}\\|/ "
    cleaned = raw.strip(strip_chars)
    raw_parts = [p.strip(strip_chars) for p in cleaned.split()]
    has_greek = any(any("\u0370" <= ch <= "\u03ff" for ch in p) for p in raw_parts)
    has_long_word = any(len(p) >= 4 and p.isalpha() for p in raw_parts)
    parts: list[str] = []
    for raw_tok in raw_parts:
        # Remove leading garbled OCR prefix + wall-line I/Ι glued before a room word
        tok = re.sub(r"^[^\s]*[«»\d][ΙI|]?(?=[Α-ΩΆΈΉΊΌΎΏA-Z]{4,})", "", raw_tok).strip(strip_chars)
        if not tok:
            continue
        if re.fullmatch(r"([a-zA-Z])\1{2,}", tok):
            continue
        if len(tok) == 1 and not tok.isdigit():
            continue
        up = tok.upper()
        if has_greek and tok.isascii() and len(tok) <= 3 and up not in _VALID_SHORT_ROOM_TOKENS:
            continue
        # Drop stray 2-3 char OCR noise tokens next to a recognized room word (e.g. "ITA KITCHEN")
        if (
            has_long_word
            and len(tok) <= 3
            and not tok.isdigit()
            and up not in _VALID_SHORT_ROOM_TOKENS
        ):
            continue
        parts.append(tok)
    if parts:
        cleaned = " ".join(parts)
    upper = cleaned.upper()
    for bad, good in _OCR_TYPO_FIXES:
        upper = upper.replace(bad, good)
    norm = normalize_label(upper.replace(".", "").replace("/", " "))
    if norm in ("wc", "w c"):
        return "W.C."
    if norm == "guest":
        return "GUEST W.C."
    if norm == "bed":
        return "BEDROOM"
    if norm in ("bq", "b q"):
        return "BBQ VERANDA"
    if norm == "ντους":
        return "ΝΤΟΥΣ"
    if "garage" in norm:
        return "GARAGE"
    if "dining" in norm and room_type == RoomType.VERANDA:
        return "BBQ / DINING VERANDA"
    return upper if len(upper) <= 42 else upper[:42].strip()


def _parse_ocr_phrases(tsv_text: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Group Tesseract TSV words into horizontal phrases, merge 2-line names, collect raw tokens."""
    line_groups: dict[tuple[str, str, str], list[tuple[str, int, int, int, int, float]]] = {}
    raw_tokens: list[str] = []
    for ln in tsv_text.splitlines()[1:]:
        cols = ln.split("\t")
        if len(cols) < 12:
            continue
        raw = cols[11].strip("«».,;:-_()[]{}\"'\\| ")
        if not raw:
            continue
        raw_tokens.append(raw)
        try:
            conf = float(cols[10])
            x, y, w, h = int(cols[6]), int(cols[7]), int(cols[8]), int(cols[9])
        except ValueError:
            continue
        if w <= 3 or h <= 3:
            continue
        norm = normalize_label(raw.replace(".", "").replace("/", ""))
        letters = sum(c.isalpha() for c in raw)
        if letters < 2:
            continue
        if len(norm) <= 2 and norm not in ("wc", "bq"):
            continue
        if conf < 18.0 and len(norm) < 5:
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
            if dy < -5 or dy > 42:
                continue
            x_ov = min(cur["x1"], p2["x1"]) - max(cur["x0"], p2["x0"])
            min_w = min(cur["x1"] - cur["x0"], p2["x1"] - p2["x0"])
            if x_ov >= -20 and (x_ov >= 0.25 * max(min_w, 1) or abs(cur["x0"] - p2["x0"]) < 36):
                cur["text"] = f"{cur['text']} {p2['text']}"
                cur["x0"] = min(cur["x0"], p2["x0"])
                cur["y0"] = min(cur["y0"], p2["y0"])
                cur["x1"] = max(cur["x1"], p2["x1"])
                cur["y1"] = max(cur["y1"], p2["y1"])
                cur["conf"] = (cur["conf"] + p2["conf"]) * 0.5
                used.add(j)
                break
        merged.append(cur)
    return merged, raw_tokens


def _classify_arch_phrase(
    text: str, rt_std: Any
) -> tuple[Literal["room", "void", "pool", "ignore"], RoomType | None]:
    clean = text.replace(".", "").replace("/", " ").strip("«» ")
    norm = normalize_label(clean)
    if any(k in norm for k in _VOID_KEYWORDS):
        return ("void", None)
    if any(k in norm for k in _POOL_KEYWORDS):
        return ("pool", None)
    if norm in ("bq", "b q", "bbq") or "bbq" in norm or "b q" in norm:
        return ("room", RoomType.VERANDA)
    if norm in ("wc", "w c", "guest", "guest wc", "guest w c"):
        return ("room", RoomType.WC)
    if "dressing" in norm or "wardrobe" in norm or "γκαρνταρομπ" in norm:
        return ("room", RoomType.STORAGE)
    if "family" in norm:
        return ("room", RoomType.LIVING_ROOM)
    if "entry" in norm or "entrance" in norm or "προθαλαμ" in norm or "εξοδ" in norm:
        return ("room", RoomType.CORRIDOR)
    if "office" in norm or "study" in norm:
        return ("room", RoomType.OPEN_OFFICE)
    if "ντους" in norm or "shower" in norm:
        return ("room", RoomType.ENSUITE)
    if "garage" in norm or "carport" in norm or "γκαραζ" in norm:
        return ("room", RoomType.STORAGE)
    if "μηχανολογικ" in norm or "ληχανολογικ" in norm:
        return ("room", RoomType.PLANT_ROOM)
    if "αποθηκ" in norm or "κελαρ" in norm or "κελλαρ" in norm:
        return ("room", RoomType.STORAGE)
    res = classify_room_label(clean, rt_std)
    if res.method != "unclassified_default":
        return ("room", res.normalized_type)
    return ("ignore", None)


def _infer_unlabeled_chamber(
    *,
    floor_label: str,
    area_m2: float,
    w_m: float,
    h_m: float,
    texture: Literal["plain", "veranda_hatch", "stair", "lift_x"],
    touches_outer: bool,
    is_commercial: bool = False,
) -> tuple[str, RoomType]:
    """Infer room label & type for a wall-enclosed chamber whose text was obscured."""
    aspect = max(w_m, h_m) / max(min(w_m, h_m), 0.1)
    if texture == "lift_x":
        return ("Lift Shaft", RoomType.LIFT_SHAFT)
    if texture == "veranda_hatch":
        return ("Covered Veranda", RoomType.VERANDA)
    if texture == "stair":
        return ("Stairwell", RoomType.STAIRWELL)
    if area_m2 <= 3.6 and aspect < 1.75:
        return ("WC / Utility", RoomType.WC)
    if aspect >= 2.25 and min(w_m, h_m) <= 2.35:
        return ("Corridor / Hall", RoomType.CORRIDOR)
    if is_commercial:
        if area_m2 >= 7.5:
            return (f"Office / Commercial Zone ({area_m2:.0f} m²)", RoomType.OPEN_OFFICE)
        return (f"Utility / Store ({area_m2:.0f} m²)", RoomType.STORAGE)
    if floor_label.upper().startswith("B"):
        if touches_outer and area_m2 <= 9.0:
            return ("External Walkway", RoomType.VERANDA)
        return (f"Basement Utility ({area_m2:.0f} m²)", RoomType.STORAGE)
    if floor_label.upper() == "GF":
        if area_m2 >= 7.5:
            return (f"Living / Family Zone ({area_m2:.0f} m²)", RoomType.LIVING_ROOM)
        return (f"Utility / Closet ({area_m2:.0f} m²)", RoomType.UTILITY)
    if area_m2 >= 7.5:
        return (f"Bedroom ({area_m2:.0f} m²)", RoomType.BEDROOM)
    return (f"Bath / Dressing ({area_m2:.0f} m²)", RoomType.BATHROOM)


def _expand_semi_open_box(
    cx: float,
    cy: float,
    is_garage: bool,
    px_per_m: float,
    draw_bounds: tuple[int, int, int, int],
) -> tuple[float, float, float, float]:
    mx0, my0, mx1, my1 = draw_bounds
    hw = px_per_m * (3.25 if is_garage else 2.25)
    hh = px_per_m * (2.95 if is_garage else 1.85)
    return (
        round(max(float(mx0), cx - hw), 1),
        round(max(float(my0), cy - hh), 1),
        round(min(float(mx1), cx + hw), 1),
        round(min(float(my1), cy + hh), 1),
    )


def _merge_ocr_batch(
    results: list[tuple[list[OcrRoomLabel], list[str]]],
    all_labels: list[OcrRoomLabel],
    all_raw_tokens: list[str],
    detected_features: set[str],
) -> None:
    """Deduplicate and merge a batch of OCR job detections into shared accumulators."""
    for found, raw_toks in results:
        all_raw_tokens.extend(raw_toks)
        for lb in found:
            if lb["kind"] == "pool":
                detected_features.add("swimming_pool")
                continue
            dup_idx = next(
                (
                    i
                    for i, e in enumerate(all_labels)
                    if abs(lb["cx"] - e["cx"]) < 36.0 and abs(lb["cy"] - e["cy"]) < 30.0
                ),
                None,
            )
            if dup_idx is None:
                all_labels.append(lb)
            elif len(lb["text"]) > len(all_labels[dup_idx]["text"]) or (
                len(lb["text"]) == len(all_labels[dup_idx]["text"])
                and lb["conf"] > all_labels[dup_idx]["conf"]
            ):
                all_labels[dup_idx] = lb


def _chamber_has_label(
    ch_mask: np.ndarray, labels: list[OcrRoomLabel], canvas_w: int, canvas_h: int
) -> bool:
    """Return True if any already-detected OCR label falls inside or near the chamber mask."""
    for lb in labels:
        ix = max(0, min(canvas_w - 1, round(lb["cx"])))
        iy = max(0, min(canvas_h - 1, round(lb["cy"])))
        if bool(
            ch_mask[
                max(0, iy - 12) : min(canvas_h, iy + 13),
                max(0, ix - 12) : min(canvas_w, ix + 13),
            ].any()
        ):
            return True
    return False


def _run_multiscale_chamber_ocr(
    canvas_img: Image.Image,
    hi_img: Image.Image,
    seg: WallSegmentationResult,
    rt_std: Any,
) -> tuple[list[OcrRoomLabel], list[str], set[str]]:
    """Run global multi-scale OCR first, then targeted zoom only for unlabeled/open-plan rooms."""
    canvas_w, canvas_h = canvas_img.size
    hi_w, hi_h = hi_img.size
    sx_to_c = float(canvas_w) / max(float(hi_w), 1.0)
    sy_to_c = float(canvas_h) / max(float(hi_h), 1.0)
    mx0, my0, mx1, my1 = seg.draw_bounds

    mid_crop = canvas_img.crop((mx0, my0, mx1, my1))
    hi_crop = hi_img.crop(
        (int(mx0 / sx_to_c), int(my0 / sy_to_c), int(mx1 / sx_to_c), int(my1 / sy_to_c))
    )
    hi_2800 = hi_crop.resize(
        (max(1, int(hi_crop.size[0] * 0.78)), max(1, int(hi_crop.size[1] * 0.78))),
        Image.Resampling.BICUBIC,
    )
    global_jobs: list[tuple[Image.Image, float, float, float, int, str]] = [
        (mid_crop, float(mx0), float(my0), 1.0, 0, "11"),
        (hi_2800, float(mx0), float(my0), sx_to_c / 0.78, 0, "11"),
    ]

    workers = _ocr_workers()
    use_warm = (
        _run_tesseract_pil is _ORIG_RUN_TESSERACT_PIL
        and _run_tesseract_stdin is _ORIG_RUN_TESSERACT_STDIN
        and _tesseract_bin() is not None
    )
    warm_pool: _SandboxedTesseractPool | None = (
        _SandboxedTesseractPool(max_workers=min(workers, 2)) if use_warm else None
    )

    def _exec_ocr(
        job: tuple[Image.Image, float, float, float, int, str],
    ) -> tuple[list[OcrRoomLabel], list[str]]:
        im, ox, oy, sc, rot, psm = job
        proc_im = ImageOps.autocontrast(im)
        if warm_pool is not None:
            tsv = _run_tesseract_pil(proc_im, psm=psm, tsv=True, warm_pool=warm_pool)
        else:
            tsv = _run_tesseract_pil(proc_im, psm=psm, tsv=True)
        phrases, raw_toks = _parse_ocr_phrases(tsv)
        iw, ih = im.size
        found: list[OcrRoomLabel] = []
        for ph in phrases:
            kind, rtype = _classify_arch_phrase(str(ph["text"]), rt_std)
            if kind == "ignore":
                continue
            px_x = (float(ph["x0"]) + float(ph["x1"])) * 0.5
            px_y = (float(ph["y0"]) + float(ph["y1"])) * 0.5
            if rot == 180:
                px_x = float(iw) - px_x
                px_y = float(ih) - px_y
            found.append(
                OcrRoomLabel(
                    text=str(ph["text"]),
                    kind=kind,
                    rtype=rtype,
                    cx=ox + px_x * sc,
                    cy=oy + px_y * sc,
                    conf=float(ph["conf"]),
                )
            )
        return found, raw_toks

    all_labels: list[OcrRoomLabel] = []
    all_raw_tokens: list[str] = []
    detected_features: set[str] = set()

    try:
        # Phase 1: Global multi-scale passes
        with ThreadPoolExecutor(max_workers=min(workers, len(global_jobs))) as pool:
            _merge_ocr_batch(
                list(pool.map(_exec_ocr, global_jobs)),
                all_labels,
                all_raw_tokens,
                detected_features,
            )

        # Phase 2: Targeted zoomed OCR only for large open-plan chambers lacking multi-zone labels
        # & truly unlabeled chambers (eliminates redundant tesseract cold loads on clean plans)
        def _chamber_distinct_label_count(mask: np.ndarray) -> int:
            mh, mw = mask.shape
            seen_texts: set[str] = set()
            for lb in all_labels:
                if lb["kind"] != "room":
                    continue
                px = round(lb["cx"])
                py = round(lb["cy"])
                if 0 <= px < mw and 0 <= py < mh and mask[py, px]:
                    seen_texts.add(lb["text"].strip().lower())
            return len(seen_texts)

        zoom_jobs: list[tuple[Image.Image, float, float, float, int, str]] = []
        sorted_chambers = sorted(seg.chambers, key=lambda c: -c.area_m2)
        labeled_flags = [
            _chamber_has_label(ch.mask, all_labels, canvas_w, canvas_h) for ch in sorted_chambers
        ]
        global_recall = (
            sum(1 for ok in labeled_flags if ok) / float(len(sorted_chambers))
            if sorted_chambers
            else 1.0
        )
        openplan_cnt = 0
        unlabeled_cnt = 0
        for ch, already_labeled in zip(sorted_chambers, labeled_flags, strict=True):
            if len(zoom_jobs) >= 18:
                break
            x0, y0, x1, y1 = ch.box
            if (
                ch.area_m2 >= 26.0
                and openplan_cnt < 3
                and _chamber_distinct_label_count(ch.mask) < 2
            ):
                openplan_cnt += 1
                mx, my = (x0 + x1) // 2, (y0 + y1) // 2
                pad = 22
                for tx0, ty0, tx1, ty1 in (
                    (x0, y0, mx + pad, my + pad),
                    (mx - pad, y0, x1, my + pad),
                    (x0, my - pad, mx + pad, y1),
                    (mx - pad, my - pad, x1, y1),
                ):
                    hx0, hy0 = max(0, int(tx0 / sx_to_c)), max(0, int(ty0 / sy_to_c))
                    hx1, hy1 = min(hi_w, int(tx1 / sx_to_c)), min(hi_h, int(ty1 / sy_to_c))
                    if hx1 - hx0 < 30 or hy1 - hy0 < 30:
                        continue
                    cr = hi_img.crop((hx0, hy0, hx1, hy1))
                    up = cr.resize(
                        (int(cr.size[0] * 1.5), int(cr.size[1] * 1.5)), Image.Resampling.BICUBIC
                    )
                    zoom_jobs.append((up, hx0 * sx_to_c, hy0 * sy_to_c, sx_to_c / 1.5, 0, "11"))
            elif not already_labeled and unlabeled_cnt < 10:
                unlabeled_cnt += 1
                hx0, hy0 = max(0, int((x0 - 8) / sx_to_c)), max(0, int((y0 - 8) / sy_to_c))
                hx1, hy1 = min(hi_w, int((x1 + 8) / sx_to_c)), min(hi_h, int((y1 + 8) / sy_to_c))
                if hx1 - hx0 < 24 or hy1 - hy0 < 24:
                    continue
                cr = hi_img.crop((hx0, hy0, hx1, hy1))
                z = 2.0 if max(cr.size) < 380 else 1.4
                up = cr.resize(
                    (int(cr.size[0] * z), int(cr.size[1] * z)), Image.Resampling.BICUBIC
                )
                zoom_jobs.append((up, hx0 * sx_to_c, hy0 * sy_to_c, sx_to_c / z, 0, "11"))
                if ch.area_m2 < 4.5 and global_recall < 0.85 and len(zoom_jobs) < 18:
                    zoom_jobs.append(
                        (up.rotate(180), hx0 * sx_to_c, hy0 * sy_to_c, sx_to_c / z, 180, "11")
                    )

        if zoom_jobs:
            with ThreadPoolExecutor(max_workers=min(workers, len(zoom_jobs))) as pool:
                _merge_ocr_batch(
                    list(pool.map(_exec_ocr, zoom_jobs)),
                    all_labels,
                    all_raw_tokens,
                    detected_features,
                )
    finally:
        if warm_pool is not None:
            warm_pool.close()

    return all_labels, all_raw_tokens, detected_features


def _map_labels_to_chambers(
    seg: WallSegmentationResult,
    all_labels: list[OcrRoomLabel],
    canvas_w: int,
    canvas_h: int,
) -> set[int]:
    """Assign OCR labels to wall-bounded chambers (pass 1: inside; pass 2: snap near-wall)."""
    assigned: set[int] = set()
    for ch in seg.chambers:
        m = ch.mask
        for li, lb in enumerate(all_labels):
            ix = max(0, min(canvas_w - 1, round(lb["cx"])))
            iy = max(0, min(canvas_h - 1, round(lb["cy"])))
            if bool(
                m[
                    max(0, iy - 10) : min(canvas_h, iy + 11),
                    max(0, ix - 10) : min(canvas_w, ix + 11),
                ].any()
            ):
                ch.labels.append(lb)
                assigned.add(li)

    # Pass 2: Snap wall-straddling labels onto the nearest unlabeled chamber (<= 26px)
    for li, lb in enumerate(all_labels):
        if li in assigned or lb["kind"] != "room" or lb["rtype"] is None:
            continue
        ix = max(0, min(canvas_w - 1, round(lb["cx"])))
        iy = max(0, min(canvas_h - 1, round(lb["cy"])))
        best_ch = None
        best_area_diff = 1e9
        for ch in seg.chambers:
            if ch.labels:
                continue
            if (
                bool(
                    ch.mask[
                        max(0, iy - 26) : min(canvas_h, iy + 27),
                        max(0, ix - 26) : min(canvas_w, ix + 27),
                    ].any()
                )
                and ch.area_m2 < best_area_diff
            ):
                best_area_diff = ch.area_m2
                best_ch = ch
        if best_ch is not None:
            best_ch.labels.append(lb)
            assigned.add(li)
    return assigned


def _merge_adjacent_verandas(
    built_rooms: list[tuple[AutoDetectedRoom, np.ndarray | None]],
    roi_shape_arr: np.ndarray,
    px_area_m2: float,
) -> list[AutoDetectedRoom]:
    """Merge wall-inferred Covered Verandas fragmented by column/hatch seams."""
    verandas = [
        (rm, mk)
        for rm, mk in built_rooms
        if rm.source == "wall_inferred" and rm.room_type == RoomType.VERANDA and mk is not None
    ]
    non_verandas = [pair for pair in built_rooms if pair not in verandas]
    merged_verandas: list[AutoDetectedRoom] = []
    if verandas:
        v_union = np.zeros_like(roi_shape_arr, dtype=bool)
        for _, mk in verandas:
            if mk is not None:
                v_union |= mk
        v_bridged = ndimage.binary_closing(v_union, structure=np.ones((22, 22), dtype=bool))
        lbl_v, n_v = ndimage.label(v_bridged)
        for vid in range(1, n_v + 1):
            vm = (lbl_v == vid) & v_union
            am2 = float(vm.sum()) * px_area_m2
            if am2 < 1.5:
                continue
            ys, xs = np.where(vm)
            poly = mask_to_orthogonal_polygon(lbl_v == vid)
            merged_verandas.append(
                AutoDetectedRoom(
                    label="Covered Veranda",
                    room_type=RoomType.VERANDA,
                    x0_px=float(xs.min()),
                    y0_px=float(ys.min()),
                    x1_px=float(xs.max()),
                    y1_px=float(ys.max()),
                    polygon_px=poly,
                    source="wall_inferred",
                    area_m2=round(am2, 2),
                    confidence=0.72,
                )
            )
    final_rooms = [rm for rm, _ in non_verandas] + merged_verandas
    final_rooms.sort(key=lambda r: -r.area_m2)
    return final_rooms


def _build_rooms_from_chambers(
    seg: WallSegmentationResult,
    all_labels: list[OcrRoomLabel],
    assigned_label_ids: set[int],
    *,
    floor_label: str,
    mm_per_px: float,
    px_per_m: float,
) -> tuple[list[AutoDetectedRoom], list[list[tuple[float, float]]], float]:
    """Convert wall chambers & semi-open labels into orthogonal rooms + excluded void polygons."""
    built_rooms: list[tuple[AutoDetectedRoom, np.ndarray | None]] = []
    void_polygons: list[list[tuple[float, float]]] = []
    voids_area_m2 = 0.0
    semiopen_garage_anchors: list[OcrRoomLabel] = []
    px_area_m2 = (mm_per_px / 1000.0) ** 2
    commercial_types = {
        RoomType.OPEN_OFFICE,
        RoomType.MEETING_ROOM,
        RoomType.RETAIL_FLOOR,
        RoomType.WAREHOUSE,
        RoomType.SERVER_ROOM,
    }
    res_types = {
        RoomType.BEDROOM,
        RoomType.MASTER_BEDROOM,
        RoomType.KITCHEN_LIVING,
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN,
        RoomType.UTILITY,
    }
    comm_hits = sum(
        1
        for ch in seg.chambers
        if ch.area_m2 >= 6.0
        for lb in ch.labels
        if lb["rtype"] in commercial_types
    )
    res_hits = sum(1 for lb in all_labels if lb["rtype"] in res_types)
    is_commercial = comm_hits > 0 and res_hits == 0 and not floor_label.upper().startswith("B")

    for ch in seg.chambers:
        room_lbs = [lb for lb in ch.labels if lb["kind"] == "room" and lb["rtype"] is not None]
        void_lbs = [lb for lb in ch.labels if lb["kind"] == "void"]
        if void_lbs and not room_lbs:
            voids_area_m2 += ch.area_m2
            vp = mask_to_orthogonal_polygon(ch.mask)
            if len(vp) >= 3:
                void_polygons.append(vp)
            continue

        # Collapse BBQ + DINING inside a single outdoor veranda into one BBQ / DINING VERANDA
        if (
            len(room_lbs) >= 2
            and any(lb["rtype"] == RoomType.VERANDA for lb in room_lbs)
            and all(lb["rtype"] in (RoomType.VERANDA, RoomType.LIVING_ROOM) for lb in room_lbs)
        ):
            best_v = next(lb for lb in room_lbs if lb["rtype"] == RoomType.VERANDA)
            room_lbs = [
                OcrRoomLabel(
                    text="BBQ / DINING VERANDA",
                    kind="room",
                    rtype=RoomType.VERANDA,
                    cx=best_v["cx"],
                    cy=best_v["cy"],
                    conf=max(lb["conf"] for lb in room_lbs),
                )
            ]

        # A tiny chamber (<12 m²) tagged "GARAGE" is a parked-car outline inside an open carport
        if len(room_lbs) == 1 and ch.area_m2 < 12.0 and "garage" in room_lbs[0]["text"].lower():
            semiopen_garage_anchors.append(room_lbs[0])
            continue

        if len(room_lbs) == 0:
            x0, y0, x1, y1 = ch.box
            w_m = (x1 - x0) * mm_per_px / 1000.0
            h_m = (y1 - y0) * mm_per_px / 1000.0
            lbl_txt, rtype = _infer_unlabeled_chamber(
                floor_label=floor_label,
                area_m2=ch.area_m2,
                w_m=w_m,
                h_m=h_m,
                texture=ch.texture,
                touches_outer=ch.touches_outer_perimeter,
                is_commercial=is_commercial,
            )
            poly = mask_to_orthogonal_polygon(ch.mask)
            built_rooms.append(
                (
                    AutoDetectedRoom(
                        label=lbl_txt,
                        room_type=rtype,
                        x0_px=float(x0),
                        y0_px=float(y0),
                        x1_px=float(x1),
                        y1_px=float(y1),
                        polygon_px=poly,
                        source="wall_inferred",
                        area_m2=round(max(1.0, ch.area_m2), 2),
                        confidence=0.62,
                    ),
                    ch.mask,
                )
            )
        elif len(room_lbs) == 1:
            lb = room_lbs[0]
            lb_rtype = lb["rtype"]
            if lb_rtype is None:
                continue
            x0, y0, x1, y1 = ch.box
            poly = mask_to_orthogonal_polygon(ch.mask)
            built_rooms.append(
                (
                    AutoDetectedRoom(
                        label=_clean_room_label(lb["text"], lb_rtype),
                        room_type=lb_rtype,
                        x0_px=float(x0),
                        y0_px=float(y0),
                        x1_px=float(x1),
                        y1_px=float(y1),
                        polygon_px=poly,
                        source="ocr_wall",
                        area_m2=round(max(1.0, ch.area_m2), 2),
                        confidence=round(min(0.99, max(0.45, lb["conf"])), 2),
                    ),
                    ch.mask,
                )
            )
        else:
            for lb, sub_m in orthogonal_partition_chamber(ch.mask, room_lbs):
                lb_rtype = lb["rtype"]
                if lb_rtype is None:
                    continue
                sub_area = float(sub_m.sum()) * px_area_m2
                if sub_area < 1.2:
                    continue
                sy, sx = np.where(sub_m)
                poly = mask_to_orthogonal_polygon(sub_m)
                built_rooms.append(
                    (
                        AutoDetectedRoom(
                            label=_clean_room_label(lb["text"], lb_rtype),
                            room_type=lb_rtype,
                            x0_px=float(sx.min()),
                            y0_px=float(sy.min()),
                            x1_px=float(sx.max()),
                            y1_px=float(sy.max()),
                            polygon_px=poly,
                            source="ocr_openplan",
                            area_m2=round(max(1.0, sub_area), 2),
                            confidence=round(min(0.99, max(0.45, lb["conf"])), 2),
                        ),
                        sub_m,
                    )
                )

    # Expand semi-open exterior spaces (open carport GARAGE, BBQ veranda) outside sealed walls
    extra_semiopen = list(semiopen_garage_anchors)
    for li, lb in enumerate(all_labels):
        if li in assigned_label_ids or lb["kind"] != "room" or lb["rtype"] is None:
            continue
        norm_lb = normalize_label(lb["text"].replace(".", "").replace("/", " "))
        if any(kw in norm_lb for kw in _SEMIOPEN_KEYWORDS):
            extra_semiopen.append(lb)

    for lb in extra_semiopen:
        lb_rtype = lb["rtype"]
        if lb_rtype is None:
            continue
        is_garage = "garage" in lb["text"].lower()
        sx0, sy0, sx1, sy1 = _expand_semi_open_box(
            lb["cx"], lb["cy"], is_garage, px_per_m, seg.draw_bounds
        )
        built_rooms = [
            (rm, mk)
            for rm, mk in built_rooms
            if not (
                rm.source == "wall_inferred"
                and rm.x0_px >= sx0 - 24.0
                and rm.x1_px <= sx1 + 24.0
                and rm.y0_px >= sy0 - 24.0
                and rm.y1_px <= sy1 + 24.0
            )
        ]
        am2 = ((sx1 - sx0) * mm_per_px / 1000.0) * ((sy1 - sy0) * mm_per_px / 1000.0)
        poly = [(sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)]
        built_rooms.append(
            (
                AutoDetectedRoom(
                    label=_clean_room_label(lb["text"], lb_rtype),
                    room_type=lb_rtype,
                    x0_px=sx0,
                    y0_px=sy0,
                    x1_px=sx1,
                    y1_px=sy1,
                    polygon_px=poly,
                    source="ocr_semiopen",
                    area_m2=round(max(1.5, am2), 2),
                    confidence=round(min(0.95, max(0.50, lb["conf"])), 2),
                ),
                None,
            )
        )

    built_rooms = _absorb_unlabeled_habitable_slivers(built_rooms, px_area_m2)
    final_rooms = _merge_adjacent_verandas(built_rooms, seg.roi, px_area_m2)
    return final_rooms, void_polygons, voids_area_m2


_HABITABLE_SLIVER_HOSTS: frozenset[RoomType] = frozenset(
    {
        RoomType.BEDROOM,
        RoomType.MASTER_BEDROOM,
        RoomType.LIVING_ROOM,
        RoomType.KITCHEN,
        RoomType.KITCHEN_LIVING,
        RoomType.OPEN_OFFICE,
    }
)


def _absorb_unlabeled_habitable_slivers(
    built_rooms: list[tuple[AutoDetectedRoom, np.ndarray | None]],
    px_area_m2: float,
) -> list[tuple[AutoDetectedRoom, np.ndarray | None]]:
    """Absorb tiny unlabeled slivers (1.0..3.5 m²) sharing >=35% perimeter with a habitable room."""
    from scipy import ndimage

    hosts = [
        i
        for i, (rm, mk) in enumerate(built_rooms)
        if rm.source.startswith("ocr_")
        and rm.room_type in _HABITABLE_SLIVER_HOSTS
        and mk is not None
    ]
    if not hosts:
        return built_rooms

    updated = list(built_rooms)
    drop_indices: set[int] = set()
    for idx, (rm, mk) in enumerate(updated):
        if (
            rm.source != "wall_inferred"
            or mk is None
            or not (1.0 <= rm.area_m2 <= 3.5)
            or rm.room_type in (RoomType.STAIRWELL, RoomType.LIFT_SHAFT, RoomType.VERANDA)
        ):
            continue
        border = mk & (~ndimage.binary_erosion(mk))
        border_px = int(border.sum())
        if border_px < 10:
            continue

        best_host = -1
        best_ratio = 0.35
        for h_idx in hosts:
            _h_rm, h_mk = updated[h_idx]
            if h_mk is None:
                continue
            h_dil = ndimage.binary_dilation(h_mk, iterations=6)
            shared_ratio = float((border & h_dil).sum()) / float(border_px)
            if shared_ratio >= best_ratio:
                best_ratio = shared_ratio
                best_host = h_idx

        if best_host >= 0:
            h_rm, h_mk = updated[best_host]
            if h_mk is None:
                continue
            merged_mk = h_mk | mk
            ys, xs = np.where(merged_mk)
            merged_area = round(max(1.0, float(merged_mk.sum()) * px_area_m2), 2)
            merged_poly = mask_to_orthogonal_polygon(merged_mk)
            updated[best_host] = (
                h_rm.model_copy(
                    update={
                        "x0_px": float(xs.min()),
                        "y0_px": float(ys.min()),
                        "x1_px": float(xs.max()),
                        "y1_px": float(ys.max()),
                        "polygon_px": merged_poly,
                        "area_m2": merged_area,
                    }
                ),
                merged_mk,
            )
            drop_indices.add(idx)

    return [item for i, item in enumerate(updated) if i not in drop_indices]


_AREA_SUFFIX_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:m2|m²|sq\.?\s*m|sqm)\b", re.IGNORECASE)


def _extract_embedded_page_labels(
    pg: Any,
    *,
    w_pt: float,
    h_pt: float,
    canvas_w: int,
    canvas_h: int,
    rt_std: Any,
) -> tuple[list[OcrRoomLabel], list[str], set[str], int | None]:
    """Extract positioned room labels from readable embedded PDF text (zero Tesseract cost)."""
    tp = pg.get_textpage()
    try:
        full_text = clean_utf8_text(tp.get_text_range())
        if not _is_readable_embedded_text(full_text):
            return [], [], set(), None

        scale_m = _SCALE_RE.search(_strip_footer_noise(full_text))
        det_scale = int(scale_m.group(1)) if scale_m else None
        raw_tokens = [tok.strip(".,;:-_()[]{}\"'") for tok in full_text.split() if tok.strip()]

        sx = float(canvas_w) / max(w_pt, 1.0)
        sy = float(canvas_h) / max(h_pt, 1.0)
        labels: list[OcrRoomLabel] = []
        features: set[str] = set()

        n_rects = min(tp.count_rects(), 600)
        for ri in range(n_rects):
            left, bottom, right, top = tp.get_rect(ri)
            snippet = " ".join(
                clean_utf8_text(tp.get_text_bounded(left, bottom, right, top)).split()
            ).strip()
            if not snippet or len(snippet) > 52:
                continue
            cleaned_snip = _AREA_SUFFIX_RE.sub("", snippet).strip(" .,:;-/()")
            if not cleaned_snip or len(cleaned_snip) < 2:
                continue
            if normalize_label(cleaned_snip) in _NON_ROOM_TOKENS:
                continue
            kind, rtype = _classify_arch_phrase(cleaned_snip, rt_std)
            if kind == "ignore":
                continue
            if kind == "pool":
                features.add("swimming_pool")
                continue
            cx = (left + right) * 0.5 * sx
            cy = (h_pt - (bottom + top) * 0.5) * sy
            if not (0.0 <= cx <= float(canvas_w) and 0.0 <= cy <= float(canvas_h)):
                continue
            dup = any(abs(cx - e["cx"]) < 28.0 and abs(cy - e["cy"]) < 24.0 for e in labels)
            if not dup:
                labels.append(
                    OcrRoomLabel(
                        text=cleaned_snip,
                        kind=kind,
                        rtype=rtype,
                        cx=cx,
                        cy=cy,
                        conf=0.96,
                    )
                )
        return labels, raw_tokens, features, det_scale
    finally:
        tp.close()


def _build_label_partition_rooms(
    room_labels: list[OcrRoomLabel],
    *,
    canvas_w: int,
    canvas_h: int,
    draw_bounds: tuple[int, int, int, int],
    mm_per_px: float,
    px_per_m: float,
) -> list[AutoDetectedRoom]:
    """Build non-overlapping orthogonal rooms from verified room labels when walls fail to seal."""
    if len(room_labels) < 2:
        return []
    mx0, my0, mx1, my1 = draw_bounds
    pad_px = max(24, round(px_per_m * 1.9))
    xs = [lb["cx"] for lb in room_labels]
    ys = [lb["cy"] for lb in room_labels]
    bx0 = max(mx0, int(min(xs) - pad_px))
    by0 = max(my0, int(min(ys) - pad_px))
    bx1 = min(mx1, int(max(xs) + pad_px))
    by1 = min(my1, int(max(ys) + pad_px))
    if bx1 - bx0 < 20 or by1 - by0 < 20:
        return []

    hull_mask = np.zeros((canvas_h, canvas_w), dtype=bool)
    hull_mask[by0:by1, bx0:bx1] = True
    px_area_m2 = (mm_per_px / 1000.0) ** 2

    rooms: list[AutoDetectedRoom] = []
    for lb, sub_m in orthogonal_partition_chamber(hull_mask, room_labels[:24]):
        lb_rtype = lb["rtype"]
        if lb_rtype is None or not bool(sub_m.any()):
            continue
        sy, sx = np.where(sub_m)
        x0, x1 = int(sx.min()), int(sx.max())
        y0, y1 = int(sy.min()), int(sy.max())
        # Cap oversized peripheral slices to realistic architectural room span around the label
        max_half = max(30, round(px_per_m * 3.6))
        cx_i, cy_i = round(lb["cx"]), round(lb["cy"])
        x0 = max(x0, cx_i - max_half)
        x1 = min(x1, cx_i + max_half)
        y0 = max(y0, cy_i - max_half)
        y1 = min(y1, cy_i + max_half)
        if x1 - x0 < 10 or y1 - y0 < 10:
            continue
        area_m2 = float((x1 - x0) * (y1 - y0)) * px_area_m2
        if area_m2 < 1.5:
            continue
        poly = [
            (float(x0), float(y0)),
            (float(x1), float(y0)),
            (float(x1), float(y1)),
            (float(x0), float(y1)),
        ]
        rooms.append(
            AutoDetectedRoom(
                label=_clean_room_label(lb["text"], lb_rtype),
                room_type=lb_rtype,
                x0_px=float(x0),
                y0_px=float(y0),
                x1_px=float(x1),
                y1_px=float(y1),
                polygon_px=poly,
                source="ocr_auto",
                area_m2=round(max(1.5, area_m2), 2),
                confidence=round(min(0.95, max(0.50, lb["conf"])), 2),
            )
        )
    rooms.sort(key=lambda r: -r.area_m2)
    return rooms


def _select_db_room(final_rooms: list[AutoDetectedRoom]) -> AutoDetectedRoom:
    """Select an indoor dry room suitable for the floor Distribution Board."""
    preferred_types = (
        RoomType.CORRIDOR,
        RoomType.UTILITY,
        RoomType.PLANT_ROOM,
        RoomType.STORAGE,
        RoomType.LIVING_ROOM,
        RoomType.OPEN_OFFICE,
        RoomType.BEDROOM,
        RoomType.KITCHEN,
    )
    for rtype in preferred_types:
        match = next((r for r in final_rooms if r.room_type == rtype), None)
        if match is not None:
            return match
    return final_rooms[0]


def _segment_with_scale_fallback(
    canvas_img: Image.Image,
    mm_per_px: float,
) -> tuple[WallSegmentationResult, float, bool]:
    """Run wall-first segmentation with automatic scale fallback on unusual sheet sizes."""
    canvas_w, canvas_h = canvas_img.size
    gray_arr = np.asarray(canvas_img, dtype=np.uint8)
    is_blank = gray_arr.size == 0 or (int(gray_arr.max()) - int(gray_arr.min())) < 10
    seg = segment_blueprint_walls_and_chambers(gray_arr, mm_per_px=mm_per_px)
    seg_area = sum(c.area_m2 for c in seg.chambers)
    if not is_blank and (not seg.chambers or seg_area < 8.0 or seg_area > 2500.0):
        alt_mm = round(18000.0 / max(float(canvas_w), float(canvas_h), 1.0), 3)
        if abs(alt_mm - mm_per_px) / max(mm_per_px, 0.1) > 0.20:
            alt_seg = segment_blueprint_walls_and_chambers(gray_arr, mm_per_px=alt_mm)
            alt_area = sum(c.area_m2 for c in alt_seg.chambers)
            if alt_seg.chambers and (not seg.chambers or 10.0 <= alt_area <= 1800.0):
                seg = alt_seg
                mm_per_px = alt_mm
    return seg, mm_per_px, is_blank


def _detect_upright_scan_rotation(canvas_img: Image.Image, base_room_count: int) -> int:
    """Probe 90° / 270° rotated scan copies when 0° OCR yields <2 room labels."""
    w, h = canvas_img.size
    sc = min(1.0, 1400.0 / max(float(w), float(h), 1.0))
    probe = (
        canvas_img.resize((max(1, int(w * sc)), max(1, int(h * sc))), Image.Resampling.BICUBIC)
        if sc < 0.99
        else canvas_img
    )
    best_rot = 0
    best_score = base_room_count * 3
    for rot_deg in (90, 270):
        txt = _run_tesseract_pil(
            ImageOps.autocontrast(probe.rotate(rot_deg, expand=True)), psm="11", tsv=False
        )
        norm = normalize_label(txt)
        room_hits = _count_room_stem_hits(norm)
        title_hit = 1 if classify_ocr_title_text(txt, 1)[1] == "floor_plan" else 0
        score = room_hits * 3 + title_hit * 2
        if score > best_score and (room_hits >= 2 or (title_hit > 0 and room_hits >= 1)):
            best_score = score
            best_rot = rot_deg
    return best_rot


def _run_floor_ocr_pass(
    canvas_img: Image.Image,
    hi_img: Image.Image | None,
    seg: WallSegmentationResult,
    rt_std: Any,
    emb_labels: list[OcrRoomLabel],
    emb_raw_tokens: list[str],
    emb_features: set[str],
) -> tuple[list[OcrRoomLabel], list[str], set[str]]:
    """Run multi-scale OCR and merge with any partial embedded PDF labels."""
    assert_hi = hi_img if hi_img is not None else canvas_img
    all_labels, all_raw_tokens, detected_features = _run_multiscale_chamber_ocr(
        canvas_img, assert_hi, seg, rt_std
    )
    detected_features |= emb_features
    all_raw_tokens.extend(emb_raw_tokens)
    for lb in emb_labels:
        if not any(
            abs(lb["cx"] - e["cx"]) < 30.0 and abs(lb["cy"] - e["cy"]) < 26.0 for e in all_labels
        ):
            all_labels.append(lb)
    return all_labels, all_raw_tokens, detected_features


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
    """Segment walls, run embedded-text or multi-scale EN+EL OCR, and cross-check vs source plan."""
    import pypdfium2 as pdfium

    rt_std = load_standards().room_templates
    emb_labels: list[OcrRoomLabel] = []
    emb_raw_tokens: list[str] = []
    emb_features: set[str] = set()

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            if page_no < 1 or page_no > len(doc):
                raise ValueError(f"Requested page {page_no} out of range (1..{len(doc)}).")
            pg = doc[page_no - 1]
            try:
                w_pt, h_pt = pg.get_size()
                canvas_scale = bounded_pdfium_scale(
                    w_pt,
                    h_pt,
                    target_max_dim_px=float(canvas_max_width_px),
                    max_scale=2.5,
                    min_scale=0.1,
                )
                est_w = max(1, round(float(w_pt) * canvas_scale))
                est_h = max(1, round(float(h_pt) * canvas_scale))

                emb_labels, emb_raw_tokens, emb_features, emb_scale = _extract_embedded_page_labels(
                    pg,
                    w_pt=float(w_pt),
                    h_pt=float(h_pt),
                    canvas_w=est_w,
                    canvas_h=est_h,
                    rt_std=rt_std,
                )
                if emb_scale is not None:
                    detected_scale = emb_scale

                if not is_ocr_available() and len(emb_labels) < 2:
                    paper_w_mm = (float(w_pt) / 72.0) * 25.4
                    mm_per_px = round((paper_w_mm * float(detected_scale)) / float(est_w), 3)
                    return AutoDetectedFloor(
                        page_no=page_no,
                        floor=floor_label,
                        title_hint=title_hint or f"Page {page_no}",
                        submain_m=submain_m,
                        detected_scale=detected_scale,
                        mm_per_px=mm_per_px,
                        image_width_px=est_w,
                        image_height_px=est_h,
                        rooms=[],
                    )

                # Render directly at native PDFium scale (no bicubic resize blur on 1px lines!)
                canvas_bmp = pg.render(scale=canvas_scale)
                try:
                    canvas_img = canvas_bmp.to_pil().convert("L")
                finally:
                    canvas_bmp.close()
                canvas_w, canvas_h = canvas_img.size
                paper_w_mm = (float(w_pt) / 72.0) * 25.4
                if paper_w_mm > 1300.0:
                    # Oversized pixel-as-point banner PDF (> ISO A0): normalize to ~18 m span
                    mm_per_px = round(18000.0 / max(float(canvas_w), float(canvas_h), 1.0), 3)
                else:
                    mm_per_px = round(
                        (paper_w_mm * float(detected_scale)) / max(float(canvas_w), 1.0), 3
                    )

                # Recompute embedded label coordinates if rendered size differed by 1px
                if emb_labels and (canvas_w != est_w or canvas_h != est_h):
                    emb_labels, emb_raw_tokens, emb_features, _ = _extract_embedded_page_labels(
                        pg,
                        w_pt=float(w_pt),
                        h_pt=float(h_pt),
                        canvas_w=canvas_w,
                        canvas_h=canvas_h,
                        rt_std=rt_std,
                    )

                hi_img: Image.Image | None = None
                if len(emb_labels) < 2:
                    hi_scale = bounded_pdfium_scale(
                        w_pt,
                        h_pt,
                        target_max_dim_px=3600.0,
                        max_scale=3.4,
                        min_scale=0.1,
                    )
                    hi_bmp = pg.render(scale=hi_scale)
                    try:
                        hi_img = hi_bmp.to_pil().convert("L")
                    finally:
                        hi_bmp.close()
            finally:
                pg.close()
        finally:
            doc.close()

    # 1. Wall-first architectural barrier, doorway & chamber segmentation (+ adaptive scale retry)
    seg, mm_per_px, is_blank_raster = _segment_with_scale_fallback(canvas_img, mm_per_px)
    px_per_m = 1000.0 / max(mm_per_px, 1.0)

    # 2. Use crisp embedded PDF text when available (>=2 room labels), else 2-phase Tesseract OCR
    if len(emb_labels) >= 2 or is_blank_raster:
        all_labels = emb_labels
        all_raw_tokens = emb_raw_tokens
        detected_features = set(emb_features)
    else:
        all_labels, all_raw_tokens, detected_features = _run_floor_ocr_pass(
            canvas_img, hi_img, seg, rt_std, emb_labels, emb_raw_tokens, emb_features
        )
        # Auto-rotate 90°/270° rotated scans upright when 0° OCR yields <2 architectural labels
        room_lbl_cnt = sum(1 for lb in all_labels if lb["kind"] == "room")
        if room_lbl_cnt < 2 and is_ocr_available():
            best_rot = _detect_upright_scan_rotation(canvas_img, room_lbl_cnt)
            if best_rot != 0:
                canvas_img = canvas_img.rotate(best_rot, expand=True)
                if hi_img is not None:
                    hi_img = hi_img.rotate(best_rot, expand=True)
                canvas_w, canvas_h = canvas_img.size
                seg, mm_per_px, _ = _segment_with_scale_fallback(canvas_img, mm_per_px)
                px_per_m = 1000.0 / max(mm_per_px, 1.0)
                all_labels, all_raw_tokens, detected_features = _run_floor_ocr_pass(
                    canvas_img, hi_img, seg, rt_std, [], [], set()
                )

    assigned_label_ids = _map_labels_to_chambers(seg, all_labels, canvas_w, canvas_h)

    printed_span_m = extract_printed_max_span_m(all_raw_tokens)
    if (
        emb_scale is None
        and printed_span_m is not None
        and seg.measured_footprint_span_m is not None
        and seg.measured_footprint_span_m > 0.5
        and seg.chambers
    ):
        ratio = printed_span_m / seg.measured_footprint_span_m
        if abs(ratio - 1.0) > 0.40 and 0.45 <= ratio <= 2.2:
            cand_total_m2 = sum(c.area_m2 for c in seg.chambers) * (ratio * ratio)
            if 25.0 <= cand_total_m2 <= 900.0:
                mm_per_px = round(mm_per_px * ratio, 3)
                px_per_m = 1000.0 / max(mm_per_px, 1.0)
                for ch in seg.chambers:
                    ch.area_m2 = round(ch.area_m2 * (ratio * ratio), 2)
                seg.measured_footprint_span_m = round(seg.measured_footprint_span_m * ratio, 2)

    # 3. Build polygonal wall-aligned rooms, exclude double-height voids & merge verandas
    final_rooms, void_polygons, voids_area_m2 = _build_rooms_from_chambers(
        seg,
        all_labels,
        assigned_label_ids,
        floor_label=floor_label,
        mm_per_px=mm_per_px,
        px_per_m=px_per_m,
    )

    # Fallback: if morphological walls did not seal, partition verified detected room labels
    if not final_rooms:
        room_lbs = [lb for lb in all_labels if lb["kind"] == "room" and lb["rtype"] is not None]
        final_rooms = _build_label_partition_rooms(
            room_lbs,
            canvas_w=canvas_w,
            canvas_h=canvas_h,
            draw_bounds=seg.draw_bounds,
            mm_per_px=mm_per_px,
            px_per_m=px_per_m,
        )

    for rm in final_rooms:
        if rm.room_type == RoomType.LIFT_SHAFT:
            detected_features.add("lift")
        elif rm.room_type == RoomType.VERANDA:
            detected_features.add("veranda")
        elif rm.room_type == RoomType.STAIRWELL:
            detected_features.add("stairwell")
        elif "garage" in rm.label.lower():
            detected_features.add("garage")

    # 4. Quantitative Source-Plan Cross-Check
    ocr_count = sum(1 for r in final_rooms if r.source.startswith("ocr_"))
    inferred_count = sum(1 for r in final_rooms if r.source == "wall_inferred")
    covered_interior_m2 = sum(r.area_m2 for r in final_rooms if r.source != "ocr_semiopen")
    total_extracted_m2 = sum(r.area_m2 for r in final_rooms)
    unassigned: list[UnassignedChamber] = []

    cross_check = build_floor_cross_check(
        floor=floor_label,
        chambers=seg.chambers,
        covered_interior_area_m2=covered_interior_m2,
        total_extracted_area_m2=total_extracted_m2,
        ocr_confirmed_count=ocr_count,
        wall_inferred_count=inferred_count,
        voids_excluded_count=len(void_polygons),
        voids_excluded_m2=voids_area_m2,
        doors_detected_count=len(seg.doors_px),
        unassigned_chambers=unassigned,
        detected_features=sorted(detected_features),
        measured_footprint_span_m=seg.measured_footprint_span_m,
        printed_max_span_m=printed_span_m,
    )

    db_px: tuple[float, float] | None = None
    if final_rooms:
        pref = _select_db_room(final_rooms)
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
        doors_px=seg.doors_px,
        underlay_segments_px=seg.underlay_segments_px,
        void_polygons_px=void_polygons,
        rooms=final_rooms,
        cross_check=cross_check,
    )


def _unique_floor_code(proposed: str, used: set[str], fallback_idx: int) -> str:
    """Guarantee every selected floor receives a unique floor identifier."""
    code = proposed.strip().upper() or ("GF" if fallback_idx == 0 else f"{fallback_idx}F")
    if code not in used:
        used.add(code)
        return code
    for cand in ("GF", "1F", "2F", "3F", "4F", "5F", "6F"):
        if cand not in used:
            used.add(cand)
            return cand
    suffix = 2
    while f"{code}_{suffix}" in used:
        suffix += 1
    out = f"{code}_{suffix}"
    used.add(out)
    return out


def auto_analyze_scanned_pdf(
    pdf_path: Path,
    *,
    target_pages: list[int] | None = None,
    max_floors: int = 4,
) -> AutoDetectedBlueprintResponse:
    """Auto-classify scanned PDF pages, extract wall-aligned rooms & cross-check vs source plan."""
    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(str(pdf_path))
        try:
            page_count = len(doc)
        finally:
            doc.close()
    if page_count == 0:
        raise ValueError("Uploaded PDF contains zero pages.")

    title_map = ocr_classify_scanned_pages(pdf_path, page_count)
    has_emb_floors = any(role == "floor_plan" for _, role, _, _ in title_map.values())
    if not is_ocr_available() and not has_emb_floors:
        return AutoDetectedBlueprintResponse(
            ocr_available=False,
            detected_floors=[],
            overall_coverage_pct=0.0,
            cross_check_status="incomplete",
            summary=(
                "Tesseract OCR unavailable on server — trace rooms manually on calibrated canvas."
            ),
        )

    if target_pages:
        candidates = [p for p in target_pages if 1 <= p <= page_count]
    else:
        floor_pages = [
            p for p, (_, role, _, _) in sorted(title_map.items()) if role == "floor_plan"
        ]
        if not floor_pages:
            floor_pages = [2, 1] if page_count >= 2 else [1]
        order_rank = {"B2": 0, "B1": 1, "GF": 2, "1F": 3, "2F": 4, "3F": 5, "4F": 6, "5F": 7}
        floor_pages.sort(
            key=lambda p: (order_rank.get(title_map.get(p, ("", "unknown", "GF", None))[2], 9), p)
        )
        candidates = floor_pages

    def _submain_for(fl: str, idx: int) -> float:
        if fl == "B1":
            return 6.0
        if fl == "GF":
            return 10.0
        if fl == "1F":
            return 16.0
        return 10.0 + idx * 5.0

    # Sequential per-floor analysis prevents nested Tesseract thread-pool CPU thrashing
    floors: list[AutoDetectedFloor] = []
    empty_fallback: list[AutoDetectedFloor] = []
    used_codes: set[str] = set()
    max_attempts = min(len(candidates), max_floors + 2)
    for pno in candidates[:max_attempts]:
        if len(floors) >= max_floors:
            break
        idx = len(floors)
        hint, _, raw_fl_lbl, det_sc = title_map.get(
            pno, (f"Page {pno}", "floor_plan", "GF" if idx == 0 else f"{idx}F", 100)
        )
        fl_lbl = _unique_floor_code(raw_fl_lbl, used_codes, idx)
        fl_res = detect_floor_rooms_on_page(
            pdf_path,
            pno,
            floor_label=fl_lbl,
            title_hint=hint,
            detected_scale=det_sc or 100,
            submain_m=_submain_for(fl_lbl, idx),
        )
        if fl_res.rooms:
            floors.append(fl_res)
        else:
            used_codes.discard(fl_lbl)
            empty_fallback.append(fl_res)

    if not floors and empty_fallback:
        floors = empty_fallback[:max_floors]

    total_rooms = sum(len(f.rooms) for f in floors)
    total_src_m2 = sum(f.cross_check.source_footprint_m2 for f in floors if f.cross_check)
    total_ext_m2 = sum(f.cross_check.extracted_rooms_m2 for f in floors if f.cross_check)
    weighted_cov = (
        round(
            sum(
                f.cross_check.footprint_coverage_pct * max(f.cross_check.source_footprint_m2, 1.0)
                for f in floors
                if f.cross_check
            )
            / max(
                sum(max(f.cross_check.source_footprint_m2, 1.0) for f in floors if f.cross_check),
                1.0,
            ),
            1,
        )
        if any(f.cross_check for f in floors)
        else 0.0
    )

    all_features = sorted(
        {feat for f in floors if f.cross_check for feat in f.cross_check.detected_features}
    )
    all_notes = [n for f in floors if f.cross_check for n in f.cross_check.notes]

    statuses = [f.cross_check.status for f in floors if f.cross_check]
    if not statuses or "incomplete" in statuses:
        overall_status: Literal["pass", "review", "incomplete"] = "incomplete"
    elif "review" in statuses:
        overall_status = "review"
    else:
        overall_status = "pass"

    fl_names = ", ".join(
        f"{f.floor} (P{f.page_no}: {len(f.rooms)} rooms"
        + (f", {f.cross_check.footprint_coverage_pct:.0f}%" if f.cross_check else "")
        + ")"
        for f in floors
    )
    summary = (
        f"Analyzed {len(floors)} floor(s), {total_rooms} wall-aligned rooms "
        f"({total_ext_m2:.0f} m² vs {total_src_m2:.0f} m² source footprint · "
        f"{weighted_cov:.0f}% coverage): {fl_names}."
        if total_rooms > 0
        else (
            f"Identified {len(floors)} floor plan page(s); "
            "review scale & add/adjust rooms on canvas."
        )
    )
    return AutoDetectedBlueprintResponse(
        ocr_available=is_ocr_available(),
        detected_floors=floors,
        overall_coverage_pct=weighted_cov,
        cross_check_status=overall_status,
        detected_features=all_features,
        cross_check_notes=all_notes,
        summary=summary,
    )
