"""Resilient DXF text sanitization & ezdxf recovery helpers for third-party/LibreDWG CAD files."""

from __future__ import annotations

import logging
import re
import tempfile
from pathlib import Path

from ezdxf import recover as ezdxf_recover
from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf
from ezdxf.filemanagement import readfile as read_dxf
from ezdxf.lldxf.const import DXFError

from cyelec.text_clean import clean_utf8_text, decode_mixed_cad_bytes

_logger = logging.getLogger(__name__)

_DXF_GROUP_CODE_RE = re.compile(r"^\s*-?\d{1,5}\s*$")
_STREAM_BYPASS_SIZE_BYTES = 14_000_000


def _repair_latin1_gbk_text(text: str) -> str:
    """Repair LibreDWG double-encoded GB18030 bytes stored as UTF-8 Latin-1 codepoints."""
    out_lines: list[str] = []
    for line in text.splitlines():
        if any(0x80 <= ord(ch) <= 0xFF for ch in line):
            try:
                fixed = line.encode("latin-1").decode("gb18030")
                if any("\u4e00" <= ch <= "\u9fff" for ch in fixed):
                    out_lines.append(fixed)
                    continue
            except (UnicodeEncodeError, UnicodeDecodeError):
                pass
        out_lines.append(line)
    return "\n".join(out_lines)


def _decode_dxf_bytes(raw: bytes) -> tuple[str, bool]:
    """Decode ASCII/UTF-8/legacy/mixed-codepage DXF bytes safely without injecting surrogates."""
    header = raw[:16384]
    is_gbk = b"ANSI_936" in header
    text, reencoded = decode_mixed_cad_bytes(raw)
    if is_gbk and any(0x80 <= ord(ch) <= 0xFF for ch in text[:32768]):
        repaired = _repair_latin1_gbk_text(text)
        if repaired != text:
            return clean_utf8_text(repaired), True
    return text, reencoded


def has_dxf_entities_section(dxf_path: Path) -> bool:
    """Fast check (<5ms) whether an ASCII DXF actually contains an ENTITIES section."""
    raw = dxf_path.read_bytes()
    if raw.startswith(b"AutoCAD Binary DXF"):
        return True
    return b"\nENTITIES\n" in raw or b"\r\nENTITIES\r\n" in raw or b"\nENTITIES\r\n" in raw


def sanitize_dxf_text_file(dxf_path: Path) -> bool:
    """Repair common LibreDWG/third-party ASCII DXF defects in place.

    Fixes:
      1. Non-UTF-8 codepage bytes (GBK/CP1252) -> clean UTF-8.
      2. Raw unescaped newlines inside TEXT/MTEXT value lines that break DXF group-code pairing.
      3. Truncated files missing the terminating `0 / EOF` marker.

    Returns True if the file was modified.
    """
    if dxf_path.stat().st_size > _STREAM_BYPASS_SIZE_BYTES:
        return False
    raw = dxf_path.read_bytes()
    # Never alter binary DXF files (start with 'AutoCAD Binary DXF')
    if raw.startswith(b"AutoCAD Binary DXF"):
        return False

    text, reencoded = _decode_dxf_bytes(raw)
    lines = text.splitlines()
    if not lines:
        return False

    fixed: list[str] = []
    expect_code = True
    repaired_newlines = False

    for line in lines:
        if expect_code:
            if _DXF_GROUP_CODE_RE.match(line):
                fixed.append(line)
                expect_code = False
            elif fixed:
                # Stray continuation line from a raw newline inside a string value
                fixed[-1] = f"{fixed[-1]}\\P{line}"
                repaired_newlines = True
            else:
                fixed.append(line)
        else:
            fixed.append(line)
            expect_code = True

    if not expect_code:
        # Odd trailing group code with no value; drop dangling code
        fixed.pop()
        repaired_newlines = True

    has_eof = len(fixed) >= 2 and fixed[-1].strip() == "EOF" and fixed[-2].strip() == "0"
    appended_eof = False
    if not has_eof:
        # Close any open section cleanly if truncated before EOF
        fixed.extend(["0", "EOF"])
        appended_eof = True

    modified = reencoded or repaired_newlines or appended_eof
    if modified:
        dxf_path.write_text("\n".join(fixed) + "\n", encoding="utf-8")
    return modified


def _safe_float(val: str) -> float | None:
    try:
        return float(val)
    except ValueError:
        return None


def _safe_int(val: str, default: int | None = None) -> int | None:
    try:
        return int(val)
    except ValueError:
        return default


def _emit_streamed_entity(
    msp: object,
    etype: str,
    pairs: list[tuple[str, str]],
) -> bool:
    """Write one parsed ASCII DXF ENTITIES record into a clean ezdxf modelspace."""
    from ezdxf.layouts.layout import Modelspace

    if not isinstance(msp, Modelspace):
        return False
    layer = "0"
    in_paperspace = False
    for code, val in pairs:
        if code == "8" and val:
            layer = clean_utf8_text(val)[:120]
        elif code == "67" and val == "1":
            in_paperspace = True
    if in_paperspace:
        return False

    attrs = {"layer": layer}
    if etype == "LINE":
        coords: dict[str, float] = {}
        for code, val in pairs:
            if code in ("10", "20", "11", "21"):
                f = _safe_float(val)
                if f is not None:
                    coords[code] = f
        if all(k in coords for k in ("10", "20", "11", "21")):
            msp.add_line(
                (coords["10"], coords["20"]), (coords["11"], coords["21"]), dxfattribs=attrs
            )
            return True
        return False

    if etype == "LWPOLYLINE":
        pts: list[tuple[float, float]] = []
        closed = False
        cur_x: float | None = None
        for code, val in pairs:
            if code == "70":
                iv = _safe_int(val)
                if iv is not None:
                    closed = bool(iv & 1)
            elif code == "10":
                cur_x = _safe_float(val)
            elif code == "20" and cur_x is not None:
                y = _safe_float(val)
                if y is not None:
                    pts.append((cur_x, y))
                cur_x = None
        if len(pts) >= 2:
            msp.add_lwpolyline(pts, close=closed, dxfattribs=attrs)
            return True
        return False

    if etype == "ARC":
        arc_d: dict[str, float] = {}
        for code, val in pairs:
            if code in ("10", "20", "40", "50", "51"):
                f = _safe_float(val)
                if f is not None:
                    arc_d[code] = f
        if all(k in arc_d for k in ("10", "20", "40", "50", "51")) and arc_d["40"] > 0.0:
            msp.add_arc(
                (arc_d["10"], arc_d["20"]),
                radius=arc_d["40"],
                start_angle=arc_d["50"],
                end_angle=arc_d["51"],
                dxfattribs=attrs,
            )
            return True
        return False

    if etype == "CIRCLE":
        cir_d: dict[str, float] = {}
        for code, val in pairs:
            if code in ("10", "20", "40"):
                f = _safe_float(val)
                if f is not None:
                    cir_d[code] = f
        if all(k in cir_d for k in ("10", "20", "40")) and cir_d["40"] > 0.0:
            msp.add_circle((cir_d["10"], cir_d["20"]), radius=cir_d["40"], dxfattribs=attrs)
            return True
        return False

    if etype in ("TEXT", "MTEXT"):
        chunks: list[str] = []
        tx: float | None = None
        ty: float | None = None
        ax: float | None = None
        ay: float | None = None
        halign = 0
        valign = 0
        for code, val in pairs:
            if code in ("3", "1"):
                chunks.append(val)
            elif code == "10":
                tx = _safe_float(val)
            elif code == "20":
                ty = _safe_float(val)
            elif code == "11":
                ax = _safe_float(val)
            elif code == "21":
                ay = _safe_float(val)
            elif code == "72":
                iv = _safe_int(val)
                if iv is not None:
                    halign = iv
            elif code == "73":
                iv = _safe_int(val)
                if iv is not None:
                    valign = iv
        content = clean_utf8_text("".join(chunks)).strip()
        px = ax if (etype == "TEXT" and (halign != 0 or valign != 0) and ax is not None) else tx
        py = ay if (etype == "TEXT" and (halign != 0 or valign != 0) and ay is not None) else ty
        if content and px is not None and py is not None:
            if etype == "MTEXT":
                mt = msp.add_mtext(content, dxfattribs=attrs)
                mt.dxf.insert = (px, py)
            else:
                msp.add_text(content, dxfattribs={**attrs, "insert": (px, py)})
            return True
        return False

    if etype == "SPLINE":
        spts: list[tuple[float, float]] = []
        sx: float | None = None
        for code, val in pairs:
            if code == "10":
                sx = _safe_float(val)
            elif code == "20" and sx is not None:
                sy = _safe_float(val)
                if sy is not None:
                    spts.append((sx, sy))
                sx = None
        if len(spts) >= 2:
            msp.add_lwpolyline(spts, close=False, dxfattribs=attrs)
            return True
        return False

    return False


_SUPPORTED_STREAM_ENTITIES = frozenset(
    {"LINE", "LWPOLYLINE", "ARC", "CIRCLE", "TEXT", "MTEXT", "SPLINE"}
)
_GEOM_ENTITY_TYPES = frozenset(
    {"LINE", "LWPOLYLINE", "POLYLINE", "SPLINE", "MLINE", "SOLID", "TRACE", "3DFACE", "INSERT"}
)


def _count_geometric_entities(doc: Drawing) -> int:
    """Count drawable structural geometry / block entities in modelspace (ignoring bare TEXT)."""
    return sum(1 for ent in doc.modelspace() if ent.dxftype() in _GEOM_ENTITY_TYPES)


def extract_clean_dxf_from_entities_section(dxf_path: Path) -> Drawing:
    """Stream-extract 2D architectural entities from a corrupt or giant (>25MB) ASCII DXF.

    Self-synchronizes around malformed group codes / raw MTEXT newlines and bypasses
    corrupt BLOCKS/OBJECTS/handle tables to build a spotless R2018 ezdxf Drawing.
    """
    raw = dxf_path.read_bytes()
    text, _ = _decode_dxf_bytes(raw)
    lines = text.splitlines()

    doc = new_dxf("R2018")
    msp = doc.modelspace()

    # Extract $INSUNITS from HEADER (first 25k lines)
    hdr_limit = min(len(lines) - 3, 25_000)
    for i in range(hdr_limit):
        if lines[i].strip() == "9" and lines[i + 1].strip() == "$INSUNITS":
            if lines[i + 2].strip() == "70":
                ins_val = _safe_int(lines[i + 3].strip())
                if ins_val is not None:
                    doc.header["$INSUNITS"] = ins_val
            break

    # Locate ENTITIES section robustly even if earlier sections had line-parity shifts
    ent_start: int | None = None
    for i in range(len(lines) - 3):
        if (
            lines[i].strip() == "0"
            and lines[i + 1].strip() == "SECTION"
            and lines[i + 2].strip() == "2"
            and lines[i + 3].strip() == "ENTITIES"
        ):
            ent_start = i + 4
            break

    if ent_start is None:
        return doc

    cur_type: str | None = None
    cur_pairs: list[tuple[str, str]] = []
    # State for legacy R12/R2000 POLYLINE -> VERTEX* -> SEQEND chains
    poly_active = False
    poly_layer = "0"
    poly_closed = False
    poly_paperspace = False
    poly_pts: list[tuple[float, float]] = []

    def _flush_entity() -> None:
        nonlocal poly_active, poly_layer, poly_closed, poly_paperspace, poly_pts
        if cur_type in _SUPPORTED_STREAM_ENTITIES:
            _emit_streamed_entity(msp, cur_type, cur_pairs)
        elif cur_type == "POLYLINE":
            poly_active = True
            poly_layer = "0"
            poly_closed = False
            poly_paperspace = False
            poly_pts = []
            for code, val in cur_pairs:
                if code == "8" and val:
                    poly_layer = clean_utf8_text(val)[:120]
                elif code == "70":
                    iv = _safe_int(val)
                    if iv is not None:
                        poly_closed = bool(iv & 1)
                elif code == "67" and val == "1":
                    poly_paperspace = True
        elif cur_type == "VERTEX" and poly_active:
            vx: float | None = None
            vy: float | None = None
            for code, val in cur_pairs:
                if code == "10":
                    vx = _safe_float(val)
                elif code == "20":
                    vy = _safe_float(val)
            if vx is not None and vy is not None:
                poly_pts.append((vx, vy))
        elif cur_type == "SEQEND" and poly_active:
            if not poly_paperspace and len(poly_pts) >= 2:
                msp.add_lwpolyline(poly_pts, close=poly_closed, dxfattribs={"layer": poly_layer})
            poly_active = False
            poly_pts = []

    _track_types = _SUPPORTED_STREAM_ENTITIES | {"POLYLINE", "VERTEX", "SEQEND"}
    i = ent_start
    n = len(lines)
    while i + 1 < n:
        c = lines[i].strip()
        if not _DXF_GROUP_CODE_RE.match(c):
            # Self-synchronize past stray unescaped newline continuation inside text
            if cur_pairs and cur_pairs[-1][0] in ("1", "3"):
                prev_c, prev_v = cur_pairs[-1]
                cur_pairs[-1] = (prev_c, f"{prev_v}\\P{lines[i]}")
            i += 1
            continue
        v = lines[i + 1].strip()
        i += 2
        if c == "0":
            _flush_entity()
            if v == "ENDSEC" or v == "EOF":
                break
            cur_type = v
            cur_pairs = []
        elif cur_type in _track_types:
            cur_pairs.append((c, v))

    if poly_active and not poly_paperspace and len(poly_pts) >= 2:
        msp.add_lwpolyline(poly_pts, close=poly_closed, dxfattribs={"layer": poly_layer})

    return doc


def _is_binary_dxf(dxf_path: Path) -> bool:
    """Return True if `dxf_path` begins with the AutoCAD Binary DXF magic header."""
    try:
        with dxf_path.open("rb") as fh:
            return fh.read(22).startswith(b"AutoCAD Binary DXF")
    except OSError:
        return False


_NON_ASCII_RUN_RE = re.compile(rb"[\x80-\xff]+")


def _detect_legacy_dxf_encoding(dxf_path: Path) -> str | None:
    """Detect override encoding (`utf-8` or `cp1253`) for pre-R2007 ASCII DXFs.

    Handles two common real-world Cyprus CAD pitfalls:
      1. `sanitize_dxf_text_file()` (e.g. `dwg2dxf --as r2000` fallback) re-encodes non-ASCII
         text to UTF-8 while keeping `$ACADVER=AC1015`; passing `encoding='utf-8'` preserves
         both readable Greek text and all BLOCKS/INSERT entities.
      2. Legacy AutoCAD R12/R2000/R2004 exports saved on English Windows default `$DWGCODEPAGE`
         to `ANSI_1252` even when room labels are raw Windows-1253 Greek bytes (which are valid
         CP1252 bytes and silently mojibake as `ÓÁËÏÍÉ` unless read as `cp1253`).
    """
    from cyelec.text_clean import _looks_like_cp1253_greek, detect_dxf_header_encoding

    if dxf_path.stat().st_size > _STREAM_BYPASS_SIZE_BYTES:
        return None
    raw = dxf_path.read_bytes()
    if raw.startswith(b"AutoCAD Binary DXF") or raw.isascii():
        return None
    codepage, is_utf8_ver = detect_dxf_header_encoding(raw)
    if is_utf8_ver:
        return None
    try:
        raw.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        pass
    if codepage not in (None, "cp1252"):
        return None
    for m in _NON_ASCII_RUN_RE.finditer(raw):
        if _looks_like_cp1253_greek(m.group(0)):
            return "cp1253"
    return None


def _read_sanitized_copy(dxf_path: Path) -> tuple[Drawing, bool, int] | None:
    """Repair encoding/line-pairing on a temporary copy and read strictly as clean UTF-8."""
    with tempfile.TemporaryDirectory(prefix="cyelec_dxfsan_") as tmp_dir:
        san_path = Path(tmp_dir) / dxf_path.name
        san_path.write_bytes(dxf_path.read_bytes())
        if not sanitize_dxf_text_file(san_path):
            return None
        try:
            return read_dxf(str(san_path), encoding="utf-8", errors="strict"), True, 0
        except Exception:
            doc, auditor = ezdxf_recover.readfile(str(san_path), errors="strict")
            return doc, True, len(auditor.errors)


def read_dxf_resilient(dxf_path: Path) -> tuple[Drawing, bool, int]:
    """Read a DXF via ezdxf, falling back to streaming/sanitized recovery on malformed exports.

    Uses `errors="strict"` on primary/recovery reads so non-UTF-8 Cyprus CP1253 / CP1252 bytes
    inside R2007+ DXFs trigger clean encoding repair rather than injecting `surrogateescape`
    code points (`\\udc80`..`\\udcff`) that crash Pydantic JSON serialization.

    Returns `(doc, was_recovered, recover_error_count)`.
    """
    # Fast streaming bypass for massive (>14 MB) ASCII DXFs (avoids >60s OBJECTS/handle O(N^2)),
    # only accepted when the ENTITIES section holds real wall/polyline geometry (not bare INSERTs).
    if dxf_path.stat().st_size > _STREAM_BYPASS_SIZE_BYTES and has_dxf_entities_section(dxf_path):
        doc = extract_clean_dxf_from_entities_section(dxf_path)
        if _count_geometric_entities(doc) >= 8:
            return doc, True, 1

    is_binary = _is_binary_dxf(dxf_path)
    primary_encoding_error = False
    try:
        legacy_enc = None if is_binary else _detect_legacy_dxf_encoding(dxf_path)
        if legacy_enc is not None:
            return read_dxf(str(dxf_path), encoding=legacy_enc, errors="strict"), False, 0
        return read_dxf(str(dxf_path), errors="strict"), False, 0
    except UnicodeDecodeError as enc_exc:
        primary_encoding_error = True
        _logger.debug(
            "Primary strict ezdxf.readfile hit non-UTF-8 bytes on '%s': %s", dxf_path.name, enc_exc
        )
    except (DXFError, ValueError, OSError) as primary_exc:
        _logger.debug("Primary ezdxf.readfile failed on '%s': %s", dxf_path.name, primary_exc)

    # Binary DXFs cannot be parsed by ASCII-only ezdxf.recover; read via surrogateescape so
    # downstream `clean_utf8_text` recovers CP1253 Greek / CP1252 symbols cleanly.
    if is_binary and primary_encoding_error:
        return read_dxf(str(dxf_path), errors="surrogateescape"), True, 0

    # Suppress verbose duplicate-handle log floods from ezdxf during recovery
    ez_logger = logging.getLogger("ezdxf")
    prev_level = ez_logger.level
    ez_logger.setLevel(logging.CRITICAL)
    try:
        # Fast path for encoding-only defects (e.g. Cyprus CP1253/CP1252 bytes inside R2007+ DXF):
        # repair encoding into clean UTF-8 immediately to preserve full BLOCKS/LAYERS fidelity.
        if primary_encoding_error:
            try:
                repaired = _read_sanitized_copy(dxf_path)
                if repaired is not None and len(repaired[0].modelspace()) > 0:
                    return repaired
            except Exception as enc_rec_exc:
                _logger.debug(
                    "Encoding-repaired ezdxf read failed on '%s': %s", dxf_path.name, enc_rec_exc
                )

        # Pass 2: Try ezdxf.recover directly (preserves BLOCKS/INSERTs/POLYLINEs/MLINEs).
        # If strict UTF-8 fails due to legacy bytes, repair encoding first or recover with
        # surrogateescape (cleaned downstream via clean_utf8_text) BEFORE dropping BLOCKS in Pass 3!
        try:
            doc, auditor = ezdxf_recover.readfile(str(dxf_path), errors="strict")
            if len(doc.modelspace()) > 0:
                return doc, True, len(auditor.errors)
        except UnicodeDecodeError as rec_enc_exc:
            _logger.debug(
                "Strict ezdxf.recover hit legacy bytes on '%s': %s", dxf_path.name, rec_enc_exc
            )
            try:
                repaired = _read_sanitized_copy(dxf_path)
                if repaired is not None and len(repaired[0].modelspace()) > 0:
                    return repaired
            except Exception as san_exc:
                _logger.debug("Sanitized copy retry failed on '%s': %s", dxf_path.name, san_exc)
            try:
                doc, auditor = ezdxf_recover.readfile(str(dxf_path), errors="surrogateescape")
                if len(doc.modelspace()) > 0:
                    return doc, True, len(auditor.errors)
            except Exception as sur_exc:
                _logger.debug(
                    "Surrogateescape ezdxf.recover failed on '%s': %s", dxf_path.name, sur_exc
                )
        except Exception as recover_exc:
            _logger.debug("Direct ezdxf.recover failed on '%s': %s", dxf_path.name, recover_exc)

        # Pass 3: Self-synchronizing ENTITIES-section streaming extractor (handles invalid handles &
        # malformed BLOCKS/POLYLINEs emitted by LibreDWG without hanging)
        if has_dxf_entities_section(dxf_path):
            try:
                streamed = extract_clean_dxf_from_entities_section(dxf_path)
                if len(streamed.modelspace()) > 0:
                    return streamed, True, 1
            except Exception as stream_exc:
                _logger.debug("Streaming DXF extract failed on '%s': %s", dxf_path.name, stream_exc)

        # Pass 4: Sanitize a temporary copy (encoding, stray newlines, missing EOF) & retry
        with tempfile.TemporaryDirectory(prefix="cyelec_dxfsan_") as tmp_dir:
            san_path = Path(tmp_dir) / dxf_path.name
            san_path.write_bytes(dxf_path.read_bytes())
            sanitize_dxf_text_file(san_path)
            try:
                return read_dxf(str(san_path), encoding="utf-8", errors="strict"), True, 0
            except Exception:
                try:
                    doc, auditor = ezdxf_recover.readfile(str(san_path), errors="strict")
                    return doc, True, len(auditor.errors)
                except UnicodeDecodeError:
                    # Last-resort fallback for legacy encodings (cleaned downstream)
                    doc, auditor = ezdxf_recover.readfile(str(san_path), errors="surrogateescape")
                    return doc, True, len(auditor.errors)
    finally:
        ez_logger.setLevel(prev_level)


def inspect_dxf_proxy_and_underlay_diagnostics(
    doc: Drawing,
    dxf_path: Path,
) -> tuple[int, list[str]]:
    """Detect AutoCAD AEC proxy entities (Revit/ArchiCAD/MEP) and unresolved raster/PDF underlays.

    Returns ``(proxy_entity_count, unresolved_underlay_refs)``.
    """
    proxy_count = 0
    underlays: set[str] = set()
    underlay_types = {"IMAGE", "PDFUNDERLAY", "DGNUNDERLAY", "DWFUNDERLAY", "OLE2FRAME"}

    for ent in doc.modelspace():
        etype = ent.dxftype()
        if etype == "ACAD_PROXY_ENTITY":
            proxy_count += 1
        elif etype in underlay_types:
            name = str(
                ent.dxf.get("image_def_handle", "") or ent.dxf.get("underlay_def_handle", "")
            )
            underlays.add(f"{etype}:{name}" if name else etype)

    for blk in doc.blocks:
        if blk.is_any_layout:
            continue
        for ent in blk:
            if ent.dxftype() == "ACAD_PROXY_ENTITY":
                proxy_count += 1

    # Also scan raw ASCII DXF bytes in case resilient streaming stripped proxy records
    if (
        proxy_count == 0
        and dxf_path.is_file()
        and dxf_path.stat().st_size <= _STREAM_BYPASS_SIZE_BYTES
    ):
        raw = dxf_path.read_bytes()
        if not raw.startswith(b"AutoCAD Binary DXF"):
            proxy_count = len(re.findall(rb"(?:\r?\n)ACAD_PROXY_ENTITY(?:\r?\n)", raw))

    return proxy_count, sorted(underlays)

