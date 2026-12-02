"""UTF-8 surrogate recovery & mixed CAD codepage sanitization for Cyprus/EU engineering files."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+")
_UTF16_SURROGATE_PAIR_RE = re.compile(r"[\ud800-\udbff][\udc00-\udfff]")
_SURROGATEESCAPE_RUN_RE = re.compile(r"[\udc80-\udcff]+")
_LONE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]+")

# Windows-1253 (Greek) alphabetic byte set (uppercase/lowercase + tonos/dialytika).
# Excluded: 0xD2 and 0xFF (unassigned in CP1253) and Western punctuation symbols.
_CP1253_CORE_ALPHA_BYTES: frozenset[int] = frozenset(
    list(range(0xC1, 0xD2))
    + list(range(0xD3, 0xDA))
    + list(range(0xE1, 0xF2))
    + list(range(0xF3, 0xFA))
)
_CP1253_EXT_ALPHA_BYTES: frozenset[int] = _CP1253_CORE_ALPHA_BYTES | frozenset(
    [0xA2, 0xB8, 0xB9, 0xBA, 0xBC, 0xBE, 0xBF, 0xC0]
    + list(range(0xDA, 0xE1))
    + list(range(0xFA, 0xFF))
)

_DXF_CODEPAGE_MAP: dict[bytes, str] = {
    b"ANSI_936": "gb18030",
    b"ANSI_1253": "cp1253",
    b"ANSI_1251": "cp1251",
    b"ANSI_1254": "cp1254",
    b"ANSI_1250": "cp1250",
    b"ANSI_1252": "cp1252",
}

# R2007+ DXF versions store text as UTF-8 by specification.
_UTF8_ACADVER_TOKENS: tuple[bytes, ...] = (
    b"AC1021",  # R2007
    b"AC1024",  # R2010
    b"AC1027",  # R2013
    b"AC1032",  # R2018
)


def _looks_like_cp1253_greek(raw_bytes: bytes) -> bool:
    """Return True when a non-UTF-8 byte run matches a contiguous CP1253 Greek word."""
    if len(raw_bytes) < 3:
        return False
    core_count = 0
    for b in raw_bytes:
        if b not in _CP1253_EXT_ALPHA_BYTES:
            return False
        if b in _CP1253_CORE_ALPHA_BYTES:
            core_count += 1
    return core_count >= 2


def _decode_surrogateescape_bytes(raw_bytes: bytes, *, codepage: str | None = None) -> str:
    """Recover readable Unicode text from raw surrogateescape bytes."""
    if codepage is not None:
        return raw_bytes.decode(codepage, errors="replace")
    try:
        return raw_bytes.decode("utf-8")
    except UnicodeDecodeError:
        pass
    if _looks_like_cp1253_greek(raw_bytes):
        return raw_bytes.decode("cp1253", errors="replace")
    return raw_bytes.decode("cp1252", errors="replace")


def clean_utf8_text(text: str, *, codepage: str | None = None) -> str:
    """Guarantee strictly valid UTF-8 & XML-safe text, recovering Cyprus CP1253/CP1252 surrogates.

    Zero-allocation fast path when `text` is already clean UTF-8 without illegal XML 1.0 control
    characters. Recovers:
      1. Adjacent UTF-16 surrogate pairs into single Unicode scalar values.
      2. Contiguous `surrogateescape` byte runs (`\\udc80`..`\\udcff`) produced by `ezdxf` or
         legacy CAD readers into readable Greek (CP1253) or Western/symbol (CP1252) Unicode.
      3. Any remaining unpaired UTF-16 surrogates (`U+D800`..`U+DFFF`) and illegal XML 1.0
         control characters (`\\x00`..`\\x08`, `\\x0b`, `\\x0c`, `\\x0e`..`\\x1f`).
    """
    if not text:
        return text

    if text.isascii():
        if _XML_ILLEGAL_CTRL_RE.search(text) is None:
            return text
        return _XML_ILLEGAL_CTRL_RE.sub("", text)

    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # Step 1: Combine valid UTF-16 surrogate pairs (e.g. non-BMP PDFium code units)
        cleaned = _UTF16_SURROGATE_PAIR_RE.sub(
            lambda m: m.group(0).encode("utf-16", "surrogatepass").decode("utf-16"),
            text,
        )
        # Step 2: Recover surrogateescape byte runs from ezdxf/legacy CAD encodings
        cleaned = _SURROGATEESCAPE_RUN_RE.sub(
            lambda m: _decode_surrogateescape_bytes(
                bytes(ord(ch) - 0xDC00 for ch in m.group(0)),
                codepage=codepage,
            ),
            cleaned,
        )
        # Step 3: Strip any remaining unrecoverable lone UTF-16 surrogates
        cleaned = _LONE_SURROGATE_RE.sub("", cleaned)
        return _XML_ILLEGAL_CTRL_RE.sub("", cleaned)

    if _XML_ILLEGAL_CTRL_RE.search(text) is None:
        return text
    return _XML_ILLEGAL_CTRL_RE.sub("", text)


def detect_dxf_header_encoding(raw: bytes) -> tuple[str | None, bool]:
    """Inspect the DXF header slice for `$DWGCODEPAGE` and whether `$ACADVER` is R2007+ UTF-8."""
    header = raw[:16384]
    codepage: str | None = None
    for token, enc in _DXF_CODEPAGE_MAP.items():
        if token in header:
            codepage = enc
            break
    is_utf8_ver = any(ver in header for ver in _UTF8_ACADVER_TOKENS)
    return codepage, is_utf8_ver


def decode_mixed_cad_bytes(raw: bytes) -> tuple[str, bool]:
    """Decode ASCII/UTF-8/legacy/mixed-encoding DXF bytes safely without injecting surrogates.

    Returns `(decoded_text, was_reencoded)`.
    """
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    if had_bom:
        raw = raw[3:]

    codepage, is_utf8_ver = detect_dxf_header_encoding(raw)
    try:
        utf_text = raw.decode("utf-8")
        return clean_utf8_text(utf_text), had_bom
    except UnicodeDecodeError:
        pass

    # Legacy pre-R2007 DXFs declaring a non-Western codepage decode cleanly in one pass.
    if not is_utf8_ver and codepage in ("gb18030", "cp1253", "cp1251", "cp1254", "cp1250"):
        try:
            return clean_utf8_text(raw.decode(codepage)), True
        except UnicodeDecodeError:
            pass

    # Mixed UTF-8 + legacy byte streams (or R2007+ files with raw CP1253 Greek / CP1252 symbols):
    # decode line-by-line so every valid UTF-8 line stays intact and only invalid byte runs are
    # recovered via explicit codepage or CP1253/CP1252 detection.
    eff_cp = codepage if codepage not in (None, "cp1252") else None
    out_lines: list[str] = []
    for raw_line in raw.split(b"\n"):
        try:
            line_str = raw_line.decode("utf-8")
        except UnicodeDecodeError:
            escaped = raw_line.decode("utf-8", errors="surrogateescape")
            line_str = clean_utf8_text(escaped, codepage=eff_cp)
        else:
            line_str = clean_utf8_text(line_str)
        out_lines.append(line_str)
    return "\n".join(out_lines), True


def _sanitize_value(val: Any) -> Any:
    """Recursively sanitize plain `str` values inside Pydantic models with zero-copy fast path."""
    val_type = type(val)
    if val_type is str:
        return clean_utf8_text(val)
    if isinstance(val, BaseModel):
        return sanitize_model_utf8(val)
    if val_type is list:
        changed = False
        new_list: list[Any] = []
        for item in val:
            cleaned_item = _sanitize_value(item)
            if cleaned_item is not item:
                changed = True
            new_list.append(cleaned_item)
        return new_list if changed else val
    if val_type is tuple:
        changed = False
        new_items: list[Any] = []
        for item in val:
            cleaned_item = _sanitize_value(item)
            if cleaned_item is not item:
                changed = True
            new_items.append(cleaned_item)
        return tuple(new_items) if changed else val
    if val_type is dict:
        changed = False
        new_dict: dict[Any, Any] = {}
        for k, v in val.items():
            ck = _sanitize_value(k)
            cv = _sanitize_value(v)
            if ck is not k or cv is not v:
                changed = True
            new_dict[ck] = cv
        return new_dict if changed else val
    return val


def sanitize_model_utf8[T: BaseModel](model: T) -> T:
    """Return `model` with all nested string fields guaranteed valid UTF-8 (zero-copy if clean)."""
    updates: dict[str, Any] = {}
    for field_name in type(model).model_fields:
        val = getattr(model, field_name)
        cleaned = _sanitize_value(val)
        if cleaned is not val:
            updates[field_name] = cleaned
    if not updates:
        return model
    return model.model_copy(update=updates)
