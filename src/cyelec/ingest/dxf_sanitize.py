"""Resilient DXF text sanitization & ezdxf recovery helpers for third-party/LibreDWG CAD files."""

from __future__ import annotations

import codecs
import contextlib
import hashlib
import logging
import os
import re
import shutil
import tempfile
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from ezdxf import recover as ezdxf_recover
from ezdxf.document import Drawing
from ezdxf.filemanagement import new as new_dxf
from ezdxf.filemanagement import readfile as read_dxf
from ezdxf.layouts.layout import Modelspace
from ezdxf.lldxf.const import DXFError

from cyelec.text_clean import (
    _CP1253_CORE_ALPHA_BYTES,
    _CP1253_EXT_ALPHA_BYTES,
    clean_utf8_text,
    decode_mixed_cad_bytes,
    detect_dxf_header_encoding,
)

_logger = logging.getLogger(__name__)

_DXF_GROUP_CODE_RE = re.compile(r"^\s*-?\d{1,5}\s*$")
_STREAM_BYPASS_SIZE_BYTES = 14_000_000
_PREFLIGHT_CHUNK_BYTES = 262_144
_HEADER_BUF_LIMIT = 16_387  # 16_384 + 3-byte UTF-8 BOM for both pre-BOM & post-BOM slices
_GBK_TRIGGER_CHAR_LIMIT = 32_768
_BINARY_DXF_MAGIC = b"AutoCAD Binary DXF"
_UTF8_BOM = b"\xef\xbb\xbf"
_LEGACY_WHOLE_FILE_CODEPAGES: frozenset[str] = frozenset(
    {"gb18030", "cp1253", "cp1251", "cp1254", "cp1250"}
)
_NON_ASCII_RUN_RE = re.compile(rb"[\x80-\xff]+")
_PROXY_ENTITY_RE = re.compile(rb"(?:\r?\n)ACAD_PROXY_ENTITY(?:\r?\n)")
_BINARY_LINE_BREAK_RE = re.compile(rb"\r\n|\n|\r")
_EXTRA_UNICODE_BREAK_RE = re.compile(r"[\x85\u2028\u2029]")


@dataclass(frozen=True, slots=True)
class _DxfPreflight:
    """Single-pass chunked binary preflight metadata for a DXF file."""

    sha256_hex: str
    file_size: int
    is_binary: bool
    is_ascii: bool
    had_bom: bool
    header_codepage: str | None
    header_is_utf8_ver: bool
    nobom_codepage: str | None
    nobom_is_utf8_ver: bool
    is_gbk: bool
    is_valid_utf8: bool
    can_decode_legacy_codepage: bool
    has_cp1253_greek_run: bool
    has_entities_section: bool
    raw_proxy_count: int


class _TextWriter(Protocol):
    """Minimal text sink protocol satisfied by file objects and `NamedTemporaryFile`."""

    def write(self, s: str, /) -> int: ...


@dataclass(slots=True)
class _DecodeState:
    """Mutable flag updated while streaming decoded DXF lines."""

    reencoded: bool = False


def _advance_cp1253_state(
    chunk: bytes,
    run_len: int,
    run_core: int,
    run_valid: bool,
) -> tuple[bool, int, int, bool]:
    """Advance exact O(1)-RAM CP1253 Greek contiguous non-ASCII run state across chunks."""
    if not chunk:
        return False, run_len, run_core, run_valid
    if chunk.isascii():
        if run_len > 0 and run_valid and run_len >= 3 and run_core >= 2:
            return True, 0, 0, True
        return False, 0, 0, True

    chunk_len = len(chunk)
    for m in _NON_ASCII_RUN_RE.finditer(chunk):
        start = m.start()
        if start > 0 and run_len > 0:
            if run_valid and run_len >= 3 and run_core >= 2:
                return True, 0, 0, True
            run_len = 0
            run_core = 0
            run_valid = True

        seg = m.group(0)
        if start == 0 and run_len > 0:
            run_len += len(seg)
        else:
            run_len = len(seg)
            run_core = 0
            run_valid = True

        if run_valid:
            for b in seg:
                if b not in _CP1253_EXT_ALPHA_BYTES:
                    run_valid = False
                    break
                if b in _CP1253_CORE_ALPHA_BYTES:
                    run_core += 1

        if m.end() < chunk_len:
            if run_valid and run_len >= 3 and run_core >= 2:
                return True, 0, 0, True
            run_len = 0
            run_core = 0
            run_valid = True

    return False, run_len, run_core, run_valid


def _feed_incremental_decoder(
    decoder: codecs.IncrementalDecoder,
    chunk: bytes,
    *,
    final: bool = False,
) -> bool:
    """Feed a chunk to a strict incremental decoder, skipping idle pure-ASCII chunks."""
    if not final and chunk.isascii() and not decoder.getstate()[0]:
        return True
    try:
        decoder.decode(chunk, final=final)
    except UnicodeDecodeError:
        return False
    return True


def _finalize_header_fields(
    header_bytes: bytes,
) -> tuple[bool, bool, str | None, bool, str | None, bool, bool]:
    """Compute exact pre-BOM and post-BOM DXF header encoding fields."""
    is_binary = header_bytes.startswith(_BINARY_DXF_MAGIC)
    had_bom = header_bytes.startswith(_UTF8_BOM)
    pre_bom = header_bytes[:16_384]
    post_bom = header_bytes[3:_HEADER_BUF_LIMIT] if had_bom else pre_bom
    hdr_cp, hdr_utf8 = detect_dxf_header_encoding(pre_bom)
    nobom_cp, nobom_utf8 = detect_dxf_header_encoding(post_bom) if had_bom else (hdr_cp, hdr_utf8)
    is_gbk = b"ANSI_936" in pre_bom
    return is_binary, had_bom, hdr_cp, hdr_utf8, nobom_cp, nobom_utf8, is_gbk


def _scan_dxf_preflight(
    dxf_path: Path,
    *,
    chunk_size: int = _PREFLIGHT_CHUNK_BYTES,
    compute_sha256: bool = True,
) -> _DxfPreflight:
    """Compute SHA-256, size, encoding/codepage, ENTITIES, and proxy metadata in one pass."""
    if chunk_size == _PREFLIGHT_CHUNK_BYTES:
        from cyelec.rust_accel import get_dxf_stream

        rust_dxf = get_dxf_stream()
        if rust_dxf is not None:
            raw_pf = rust_dxf.preflight_scan_dxf(str(dxf_path), compute_sha256)
            return _DxfPreflight(
                sha256_hex=raw_pf["sha256_hex"],
                file_size=raw_pf["file_size"],
                is_binary=raw_pf["is_binary"],
                is_ascii=raw_pf["is_ascii"],
                had_bom=raw_pf["had_bom"],
                header_codepage=raw_pf["header_codepage"],
                header_is_utf8_ver=raw_pf["header_is_utf8_ver"],
                nobom_codepage=raw_pf["nobom_codepage"],
                nobom_is_utf8_ver=raw_pf["nobom_is_utf8_ver"],
                is_gbk=raw_pf["is_gbk"],
                is_valid_utf8=raw_pf["is_valid_utf8"],
                can_decode_legacy_codepage=raw_pf["can_decode_legacy_codepage"],
                has_cp1253_greek_run=raw_pf["has_cp1253_greek_run"],
                has_entities_section=raw_pf["has_entities_section"],
                raw_proxy_count=raw_pf["raw_proxy_count"],
            )

    hasher = hashlib.sha256() if compute_sha256 else None
    file_size = 0
    is_ascii = True
    is_valid_utf8 = True
    utf_dec = codecs.getincrementaldecoder("utf-8")("strict")

    header_buf = bytearray()
    header_ready = False
    is_binary = False
    had_bom = False
    hdr_cp: str | None = None
    hdr_utf8 = False
    nobom_cp: str | None = None
    nobom_utf8 = False
    is_gbk = False

    cp_dec: codecs.IncrementalDecoder | None = None
    can_decode_cp = False
    track_cp1253 = False
    has_cp1253 = False
    run_len = 0
    run_core = 0
    run_valid = True

    has_entities = False
    ent_tail = b""
    proxy_count = 0
    proxy_carry = b""
    proxy_overflow = False

    def _init_header_trackers() -> None:
        nonlocal header_ready, is_binary, had_bom, hdr_cp, hdr_utf8, nobom_cp, nobom_utf8, is_gbk
        nonlocal cp_dec, can_decode_cp, track_cp1253, has_cp1253, run_len, run_core, run_valid
        header_bytes = bytes(header_buf)
        (
            is_binary,
            had_bom,
            hdr_cp,
            hdr_utf8,
            nobom_cp,
            nobom_utf8,
            is_gbk,
        ) = _finalize_header_fields(header_bytes)
        header_ready = True
        if is_binary:
            return
        if not nobom_utf8 and nobom_cp in _LEGACY_WHOLE_FILE_CODEPAGES:
            cp_dec = codecs.getincrementaldecoder(nobom_cp)("strict")
            can_decode_cp = _feed_incremental_decoder(
                cp_dec, header_bytes[3:] if had_bom else header_bytes
            )
        if not hdr_utf8 and hdr_cp in (None, "cp1252") and file_size <= _STREAM_BYPASS_SIZE_BYTES:
            track_cp1253 = True
            has_cp1253, run_len, run_core, run_valid = _advance_cp1253_state(
                header_bytes, 0, 0, True
            )

    with dxf_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            if hasher is not None:
                hasher.update(chunk)
            file_size += len(chunk)

            if not header_ready:
                need = _HEADER_BUF_LIMIT - len(header_buf)
                head_part = chunk[:need]
                tail_part = chunk[need:]
                header_buf.extend(head_part)
                if len(header_buf) == _HEADER_BUF_LIMIT:
                    _init_header_trackers()
                    if not is_binary and tail_part:
                        if can_decode_cp and cp_dec is not None:
                            can_decode_cp = _feed_incremental_decoder(cp_dec, tail_part)
                        if track_cp1253 and not has_cp1253:
                            if file_size > _STREAM_BYPASS_SIZE_BYTES:
                                track_cp1253 = False
                                has_cp1253 = False
                            else:
                                has_cp1253, run_len, run_core, run_valid = _advance_cp1253_state(
                                    tail_part, run_len, run_core, run_valid
                                )
            elif not is_binary:
                if can_decode_cp and cp_dec is not None:
                    can_decode_cp = _feed_incremental_decoder(cp_dec, chunk)
                if track_cp1253 and not has_cp1253:
                    if file_size > _STREAM_BYPASS_SIZE_BYTES:
                        track_cp1253 = False
                        has_cp1253 = False
                    else:
                        has_cp1253, run_len, run_core, run_valid = _advance_cp1253_state(
                            chunk, run_len, run_core, run_valid
                        )

            if not (header_ready and is_binary):
                if is_ascii and not chunk.isascii():
                    is_ascii = False
                if is_valid_utf8:
                    is_valid_utf8 = _feed_incremental_decoder(utf_dec, chunk)
                if not has_entities:
                    ebuf = ent_tail + chunk
                    if b"\nENTITIES\n" in ebuf or b"\nENTITIES\r\n" in ebuf:
                        has_entities = True
                        ent_tail = b""
                    else:
                        ent_tail = ebuf[-10:]
                if not proxy_overflow:
                    if file_size > _STREAM_BYPASS_SIZE_BYTES:
                        proxy_overflow = True
                        proxy_count = 0
                        proxy_carry = b""
                    else:
                        pbuf = proxy_carry + chunk
                        matches = list(_PROXY_ENTITY_RE.finditer(pbuf))
                        consumed = matches[-1].end() if matches else 0
                        proxy_count += len(matches)
                        proxy_carry = pbuf[max(consumed, len(pbuf) - 20) :]

    if not header_ready:
        _init_header_trackers()

    if is_binary:
        return _DxfPreflight(
            sha256_hex=hasher.hexdigest() if hasher is not None else "",
            file_size=file_size,
            is_binary=True,
            is_ascii=False,
            had_bom=False,
            header_codepage=None,
            header_is_utf8_ver=False,
            nobom_codepage=None,
            nobom_is_utf8_ver=False,
            is_gbk=False,
            is_valid_utf8=False,
            can_decode_legacy_codepage=False,
            has_cp1253_greek_run=False,
            has_entities_section=True,
            raw_proxy_count=0,
        )

    if is_valid_utf8:
        is_valid_utf8 = _feed_incremental_decoder(utf_dec, b"", final=True)
    if can_decode_cp and cp_dec is not None:
        can_decode_cp = _feed_incremental_decoder(cp_dec, b"", final=True)
    if file_size > _STREAM_BYPASS_SIZE_BYTES:
        has_cp1253 = False
        proxy_count = 0
    elif track_cp1253 and not has_cp1253 and run_len > 0:
        has_cp1253 = run_valid and run_len >= 3 and run_core >= 2

    return _DxfPreflight(
        sha256_hex=hasher.hexdigest() if hasher is not None else "",
        file_size=file_size,
        is_binary=False,
        is_ascii=is_ascii,
        had_bom=had_bom,
        header_codepage=hdr_cp,
        header_is_utf8_ver=hdr_utf8,
        nobom_codepage=nobom_cp,
        nobom_is_utf8_ver=nobom_utf8,
        is_gbk=is_gbk,
        is_valid_utf8=is_valid_utf8,
        can_decode_legacy_codepage=can_decode_cp,
        has_cp1253_greek_run=has_cp1253,
        has_entities_section=has_entities,
        raw_proxy_count=proxy_count,
    )


def _iter_binary_lines(
    dxf_path: Path,
    *,
    skip_bom: bool,
    chunk_size: int = _PREFLIGHT_CHUNK_BYTES,
) -> Iterator[tuple[bytes, bytes]]:
    """Stream `(line_bytes, sep_bytes)` splitting on `\\r\\n`, `\\n`, and `\\r` in flat RAM."""
    pending_parts: list[bytes] = []
    pending_cr = False
    bom_remaining = len(_UTF8_BOM) if skip_bom else 0

    with dxf_path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            if bom_remaining:
                if len(chunk) <= bom_remaining:
                    bom_remaining -= len(chunk)
                    continue
                chunk = chunk[bom_remaining:]
                bom_remaining = 0

            pos = 0
            if pending_cr:
                pending_cr = False
                line_bytes = b"".join(pending_parts) if pending_parts else b""
                pending_parts.clear()
                if chunk.startswith(b"\n"):
                    yield line_bytes, b"\r\n"
                    pos = 1
                else:
                    yield line_bytes, b"\r"

            chunk_len = len(chunk)
            for m in _BINARY_LINE_BREAK_RE.finditer(chunk, pos):
                sep = m.group(0)
                seg = chunk[pos : m.start()]
                if sep == b"\r" and m.end() == chunk_len:
                    if seg:
                        pending_parts.append(seg)
                    pending_cr = True
                    pos = chunk_len
                    break
                if pending_parts:
                    if seg:
                        pending_parts.append(seg)
                    line_bytes = b"".join(pending_parts)
                    pending_parts.clear()
                else:
                    line_bytes = seg
                yield line_bytes, sep
                pos = m.end()

            if not pending_cr and pos < chunk_len:
                pending_parts.append(chunk[pos:])

    if pending_cr:
        yield (b"".join(pending_parts) if pending_parts else b""), b"\r"
    elif pending_parts:
        yield b"".join(pending_parts), b""


def _decode_raw_line(
    raw_line: bytes,
    *,
    mode: str,
    codepage: str | None,
    eff_cp: str | None,
) -> str:
    """Decode one binary DXF line using the exact preflight-selected branch."""
    if mode == "utf-8":
        return clean_utf8_text(raw_line.decode("utf-8"))
    if mode == "codepage" and codepage is not None:
        return clean_utf8_text(raw_line.decode(codepage))
    try:
        line_str = raw_line.decode("utf-8")
    except UnicodeDecodeError:
        escaped = raw_line.decode("utf-8", errors="surrogateescape")
        return clean_utf8_text(escaped, codepage=eff_cp)
    return clean_utf8_text(line_str)


def _split_decoded_line(decoded: str, has_sep: bool) -> list[str]:
    """Split a cleaned decoded line matching exact `str.splitlines()` semantics."""
    if _EXTRA_UNICODE_BREAK_RE.search(decoded) is None:
        if has_sep or decoded:
            return [decoded]
        return []
    return (decoded + "\n").splitlines() if has_sep else decoded.splitlines()


def _repair_latin1_gbk_line(line: str) -> tuple[str, bool]:
    """Repair one double-encoded GB18030 line if it yields CJK characters."""
    if any(0x80 <= ord(ch) <= 0xFF for ch in line):
        try:
            fixed = line.encode("latin-1").decode("gb18030")
            if any("\u4e00" <= ch <= "\u9fff" for ch in fixed):
                return clean_utf8_text(fixed), True
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
    return line, False


def _emit_gbk_repaired_lines(
    pairs: Iterator[tuple[str, bytes]],
    state: _DecodeState,
) -> Iterator[str]:
    """Stream lines with `_repair_latin1_gbk_text` parity, updating `state.reencoded`."""
    prev_line: str | None = None
    prev_was_repaired = False
    last_had_sep = False
    saw_any = False

    def _yield_line(line: str, was_repaired: bool, has_following: bool) -> Iterator[str]:
        if not has_following and not line:
            return
        if was_repaired and _EXTRA_UNICODE_BREAK_RE.search(line) is not None:
            parts = (line + "\n").splitlines() if has_following else line.splitlines()
            yield from parts
            return
        yield line

    for decoded, sep in pairs:
        has_sep = bool(sep)
        if not decoded and not has_sep:
            continue
        saw_any = True
        last_had_sep = has_sep
        if sep in (b"\r\n", b"\r") or _EXTRA_UNICODE_BREAK_RE.search(decoded) is not None:
            state.reencoded = True
        for logical in _split_decoded_line(decoded, has_sep):
            repaired, changed = _repair_latin1_gbk_line(logical)
            if changed:
                state.reencoded = True
            if prev_line is not None:
                yield from _yield_line(prev_line, prev_was_repaired, has_following=True)
            prev_line = repaired
            prev_was_repaired = changed

    if saw_any and last_had_sep:
        state.reencoded = True
    if prev_line is not None:
        yield from _yield_line(prev_line, prev_was_repaired, has_following=False)


def _iter_decoded_dxf_lines(
    dxf_path: Path,
    preflight: _DxfPreflight,
    state: _DecodeState,
    *,
    chunk_size: int = _PREFLIGHT_CHUNK_BYTES,
) -> Iterator[str]:
    """Stream decoded, cleaned DXF lines with exact `_decode_dxf_bytes().splitlines()` parity."""
    if preflight.is_valid_utf8:
        mode = "utf-8"
        codepage: str | None = None
        eff_cp: str | None = None
        state.reencoded = preflight.had_bom
    elif (
        not preflight.nobom_is_utf8_ver
        and preflight.nobom_codepage in _LEGACY_WHOLE_FILE_CODEPAGES
        and preflight.can_decode_legacy_codepage
    ):
        mode = "codepage"
        codepage = preflight.nobom_codepage
        eff_cp = None
        state.reencoded = True
    else:
        mode = "mixed"
        codepage = None
        eff_cp = (
            preflight.nobom_codepage if preflight.nobom_codepage not in (None, "cp1252") else None
        )
        state.reencoded = True

    def _raw_decoded_pairs() -> Iterator[tuple[str, bytes]]:
        pending: tuple[str, bytes] | None = None
        for raw_line, sep in _iter_binary_lines(
            dxf_path, skip_bom=preflight.had_bom, chunk_size=chunk_size
        ):
            decoded = _decode_raw_line(raw_line, mode=mode, codepage=codepage, eff_cp=eff_cp)
            if pending is not None:
                prev_decoded, prev_sep = pending
                if prev_sep == b"\r" and raw_line != b"" and not decoded and sep == b"\n":
                    yield prev_decoded, b"\r\n"
                    pending = None
                    continue
                yield prev_decoded, prev_sep
            pending = (decoded, sep)
        if pending is not None:
            yield pending

    raw_iter = _raw_decoded_pairs()
    if not preflight.is_gbk:
        for decoded, sep in raw_iter:
            yield from _split_decoded_line(decoded, bool(sep))
        return

    buffered: list[tuple[str, bytes]] = []
    buffered_chars = 0
    trigger_gbk = False
    for decoded, sep in raw_iter:
        buffered.append((decoded, sep))
        rem = _GBK_TRIGGER_CHAR_LIMIT - buffered_chars
        if rem > 0 and any(0x80 <= ord(ch) <= 0xFF for ch in decoded[:rem]):
            trigger_gbk = True
            break
        buffered_chars += len(decoded) + len(sep)
        if buffered_chars >= _GBK_TRIGGER_CHAR_LIMIT:
            break

    def _chained_pairs() -> Iterator[tuple[str, bytes]]:
        yield from buffered
        yield from raw_iter

    if not trigger_gbk:
        for decoded, sep in _chained_pairs():
            yield from _split_decoded_line(decoded, bool(sep))
        return

    yield from _emit_gbk_repaired_lines(_chained_pairs(), state)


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
    """Fast streaming check whether a DXF is binary or contains an ASCII ENTITIES section."""
    tail = b""
    checked_magic = False
    magic_buf = bytearray()
    with dxf_path.open("rb") as fh:
        while True:
            chunk = fh.read(_PREFLIGHT_CHUNK_BYTES)
            if not chunk:
                break
            if not checked_magic:
                magic_buf.extend(chunk[: len(_BINARY_DXF_MAGIC) - len(magic_buf)])
                if len(magic_buf) >= len(_BINARY_DXF_MAGIC):
                    checked_magic = True
                    if bytes(magic_buf).startswith(_BINARY_DXF_MAGIC):
                        return True
            buf = tail + chunk
            if b"\nENTITIES\n" in buf or b"\nENTITIES\r\n" in buf:
                return True
            tail = buf[-10:]
    return bytes(magic_buf).startswith(_BINARY_DXF_MAGIC)


def _stream_sanitize_lines(
    dxf_path: Path,
    preflight: _DxfPreflight,
    out_fh: _TextWriter | None,
) -> tuple[bool, bool]:
    """Run the 1-line lookback DXF sanitizer over streamed decoded lines.

    Returns ``(has_input_lines, modified)``. When ``out_fh`` is ``None``, executes in
    dry-run mode with O(1) RAM and zero filesystem writes.
    """
    state = _DecodeState()
    pending_line: str | None = None
    expect_code = True
    repaired_newlines = False
    saw_input = False
    emitted_count = 0
    last2 = ""
    last1 = ""

    def _emit(text_line: str) -> None:
        nonlocal emitted_count, last2, last1
        if out_fh is not None:
            out_fh.write(text_line)
            out_fh.write("\n")
        last2 = last1
        last1 = text_line
        emitted_count += 1

    for line in _iter_decoded_dxf_lines(dxf_path, preflight, state):
        saw_input = True
        if expect_code:
            if _DXF_GROUP_CODE_RE.match(line):
                if pending_line is not None:
                    _emit(pending_line)
                pending_line = line
                expect_code = False
            elif pending_line is not None:
                # Stray continuation line from a raw newline inside a string value
                pending_line = f"{pending_line}\\P{line}"
                repaired_newlines = True
            else:
                pending_line = line
        else:
            if pending_line is not None:
                _emit(pending_line)
            pending_line = line
            expect_code = True

    if not saw_input:
        return False, False

    if not expect_code:
        # Odd trailing group code with no value; drop dangling code
        pending_line = None
        repaired_newlines = True
    elif pending_line is not None:
        _emit(pending_line)

    has_eof = emitted_count >= 2 and last1.strip() == "EOF" and last2.strip() == "0"
    appended_eof = False
    if not has_eof:
        # Close any open section cleanly if truncated before EOF
        _emit("0")
        _emit("EOF")
        appended_eof = True

    modified = state.reencoded or repaired_newlines or appended_eof
    return True, modified


def _sanitize_dxf_to_path(
    src_path: Path,
    dst_path: Path,
    preflight: _DxfPreflight,
) -> bool:
    """Stream-sanitize `src_path` directly into `dst_path`; return True if modified."""
    if preflight.file_size > _STREAM_BYPASS_SIZE_BYTES or preflight.is_binary:
        return False
    if not preflight.is_gbk:
        from cyelec.rust_accel import get_dxf_stream

        rust_dxf = get_dxf_stream()
        if rust_dxf is not None:
            return bool(rust_dxf.sanitize_dxf_file(str(src_path), str(dst_path)))
    with dst_path.open("w", encoding="utf-8", newline="\n") as out_fh:
        has_input, modified = _stream_sanitize_lines(src_path, preflight, out_fh)
    return has_input and modified


def sanitize_dxf_text_file(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
) -> bool:
    """Repair common LibreDWG/third-party ASCII DXF defects in place using streaming I/O.

    Fixes:
      1. Non-UTF-8 codepage bytes (GBK/CP1252) -> clean UTF-8.
      2. Raw unescaped newlines inside TEXT/MTEXT value lines that break DXF group-code pairing.
      3. Truncated files missing the terminating `0 / EOF` marker.

    Returns True if the file was modified. Clean files and read-only parent directories
    are left untouched (no temporary files are created unless `modified` is True).
    """
    if _preflight is None:
        if dxf_path.stat().st_size > _STREAM_BYPASS_SIZE_BYTES:
            return False
        preflight = _scan_dxf_preflight(dxf_path, compute_sha256=False)
    else:
        preflight = _preflight

    if preflight.file_size > _STREAM_BYPASS_SIZE_BYTES or preflight.is_binary:
        return False

    has_input, modified = _stream_sanitize_lines(dxf_path, preflight, None)
    if not has_input or not modified:
        return False

    tmp_path: str | None = None
    replaced = False
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=".cyelec_san_",
            suffix=".dxf",
            dir=str(dxf_path.parent),
            delete=False,
        ) as tmp_fh:
            tmp_path = tmp_fh.name
            _stream_sanitize_lines(dxf_path, preflight, tmp_fh)
        with contextlib.suppress(OSError):
            shutil.copymode(dxf_path, tmp_path)
        os.replace(tmp_path, dxf_path)
        replaced = True
    finally:
        if tmp_path is not None and not replaced:
            with contextlib.suppress(OSError):
                os.unlink(tmp_path)
    return True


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


_TRACKED_STREAM_ENTITIES = _SUPPORTED_STREAM_ENTITIES | {"POLYLINE", "VERTEX", "SEQEND"}


@dataclass(slots=True)
class _PolylineStreamState:
    """Streaming accumulator for legacy R12/R2000 POLYLINE -> VERTEX* -> SEQEND chains."""

    active: bool = False
    layer: str = "0"
    closed: bool = False
    paperspace: bool = False
    pts: list[tuple[float, float]] = field(default_factory=list)


def _flush_streamed_entity(
    msp: Modelspace,
    cur_type: str | None,
    cur_pairs: list[tuple[str, str]],
    poly: _PolylineStreamState,
) -> None:
    """Emit a completed entity record or update active legacy POLYLINE chain state."""
    if cur_type in _SUPPORTED_STREAM_ENTITIES:
        _emit_streamed_entity(msp, cur_type, cur_pairs)
    elif cur_type == "POLYLINE":
        poly.active = True
        poly.layer = "0"
        poly.closed = False
        poly.paperspace = False
        poly.pts = []
        for code, val in cur_pairs:
            if code == "8" and val:
                poly.layer = clean_utf8_text(val)[:120]
            elif code == "70":
                iv = _safe_int(val)
                if iv is not None:
                    poly.closed = bool(iv & 1)
            elif code == "67" and val == "1":
                poly.paperspace = True
    elif cur_type == "VERTEX" and poly.active:
        vx: float | None = None
        vy: float | None = None
        for code, val in cur_pairs:
            if code == "10":
                vx = _safe_float(val)
            elif code == "20":
                vy = _safe_float(val)
        if vx is not None and vy is not None:
            poly.pts.append((vx, vy))
    elif cur_type == "SEQEND" and poly.active:
        if not poly.paperspace and len(poly.pts) >= 2:
            msp.add_lwpolyline(poly.pts, close=poly.closed, dxfattribs={"layer": poly.layer})
        poly.active = False
        poly.pts = []


def extract_clean_dxf_from_entities_section(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
) -> Drawing:
    """Stream-extract 2D architectural entities from a corrupt or giant (>14MB) ASCII DXF.

    Self-synchronizes around malformed group codes / raw MTEXT newlines and bypasses
    corrupt BLOCKS/OBJECTS/handle tables to build a spotless R2018 ezdxf Drawing in flat RAM.
    """
    preflight = (
        _preflight
        if _preflight is not None
        else _scan_dxf_preflight(dxf_path, compute_sha256=False)
    )
    doc = new_dxf("R2018")
    msp = doc.modelspace()
    if not preflight.is_gbk and not preflight.is_binary:
        from cyelec.rust_accel import get_dxf_stream

        rust_dxf = get_dxf_stream()
        if rust_dxf is not None:
            ins_val, streamed_ents = rust_dxf.stream_extract_entities(str(dxf_path))
            if ins_val is not None:
                doc.header["$INSUNITS"] = int(ins_val)
            poly_rust = _PolylineStreamState()
            for etype, pairs in streamed_ents:
                _flush_streamed_entity(msp, etype, pairs, poly_rust)
            if poly_rust.active and not poly_rust.paperspace and len(poly_rust.pts) >= 2:
                msp.add_lwpolyline(
                    poly_rust.pts, close=poly_rust.closed, dxfattribs={"layer": poly_rust.layer}
                )
            return doc

    state = _DecodeState()
    line_iter = _iter_decoded_dxf_lines(dxf_path, preflight, state)

    win: deque[str] = deque(maxlen=4)
    total_read = 0
    insunits_done = False

    def _check_insunits() -> None:
        nonlocal insunits_done
        if insunits_done or len(win) < 4:
            return
        win_start = total_read - 4
        if win_start >= 25_000:
            insunits_done = True
            return
        if win[0].strip() == "9" and win[1].strip() == "$INSUNITS":
            if win[2].strip() == "70":
                ins_val = _safe_int(win[3].strip())
                if ins_val is not None:
                    doc.header["$INSUNITS"] = ins_val
            insunits_done = True

    def _pull() -> str | None:
        nonlocal total_read
        nxt = next(line_iter, None)
        if nxt is None:
            return None
        total_read += 1
        if not insunits_done:
            win.append(nxt)
            _check_insunits()
        return nxt

    # Locate ENTITIES section across every line parity while scanning $INSUNITS in first 25k lines
    ent_win: deque[str] = deque(maxlen=4)
    found_entities = False
    while True:
        line = _pull()
        if line is None:
            break
        ent_win.append(line)
        if (
            len(ent_win) == 4
            and ent_win[0].strip() == "0"
            and ent_win[1].strip() == "SECTION"
            and ent_win[2].strip() == "2"
            and ent_win[3].strip() == "ENTITIES"
        ):
            found_entities = True
            break

    if not found_entities:
        return doc

    cur_type: str | None = None
    cur_pairs: list[tuple[str, str]] = []
    poly = _PolylineStreamState()

    cur_line = _pull()
    next_line = _pull() if cur_line is not None else None
    while cur_line is not None and next_line is not None:
        c = cur_line.strip()
        if not _DXF_GROUP_CODE_RE.match(c):
            # Self-synchronize past stray unescaped newline continuation inside text
            if cur_pairs and cur_pairs[-1][0] in ("1", "3"):
                prev_c, prev_v = cur_pairs[-1]
                cur_pairs[-1] = (prev_c, f"{prev_v}\\P{cur_line}")
            cur_line = next_line
            next_line = _pull()
            continue
        v = next_line.strip()
        if c == "0":
            _flush_streamed_entity(msp, cur_type, cur_pairs, poly)
            if v in ("ENDSEC", "EOF"):
                break
            cur_type = v
            cur_pairs = []
        elif cur_type in _TRACKED_STREAM_ENTITIES:
            cur_pairs.append((c, v))
        cur_line = _pull()
        next_line = _pull() if cur_line is not None else None

    # Preserve exact baseline behavior if $INSUNITS appears after ENTITIES within lines 0..24_999
    while not insunits_done and total_read < 25_003:
        if _pull() is None:
            break

    if poly.active and not poly.paperspace and len(poly.pts) >= 2:
        msp.add_lwpolyline(poly.pts, close=poly.closed, dxfattribs={"layer": poly.layer})

    return doc


def _is_binary_dxf(dxf_path: Path) -> bool:
    """Return True if `dxf_path` begins with the AutoCAD Binary DXF magic header."""
    try:
        with dxf_path.open("rb") as fh:
            return fh.read(22).startswith(_BINARY_DXF_MAGIC)
    except OSError:
        return False


def _legacy_encoding_from_preflight(preflight: _DxfPreflight) -> str | None:
    """Resolve optional override encoding (`utf-8` or `cp1253`) from preflight metadata."""
    if (
        preflight.file_size > _STREAM_BYPASS_SIZE_BYTES
        or preflight.is_binary
        or preflight.is_ascii
        or preflight.header_is_utf8_ver
    ):
        return None
    if preflight.is_valid_utf8:
        return "utf-8"
    if preflight.header_codepage not in (None, "cp1252"):
        return None
    if preflight.has_cp1253_greek_run:
        return "cp1253"
    return None


def _detect_legacy_dxf_encoding(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
) -> str | None:
    """Detect override encoding (`utf-8` or `cp1253`) for pre-R2007 ASCII DXFs.

    Handles two common real-world Cyprus CAD pitfalls:
      1. `sanitize_dxf_text_file()` (e.g. `dwg2dxf --as r2000` fallback) re-encodes non-ASCII
         text to UTF-8 while keeping `$ACADVER=AC1015`; passing `encoding='utf-8'` preserves
         both readable Greek text and all BLOCKS/INSERT entities.
      2. Legacy AutoCAD R12/R2000/R2004 exports saved on English Windows default `$DWGCODEPAGE`
         to `ANSI_1252` even when room labels are raw Windows-1253 Greek bytes (which are valid
         CP1252 bytes and silently mojibake as `ÓÁËÏÍÉ` unless read as `cp1253`).
    """
    if _preflight is not None:
        return _legacy_encoding_from_preflight(_preflight)
    if dxf_path.stat().st_size > _STREAM_BYPASS_SIZE_BYTES:
        return None
    return _legacy_encoding_from_preflight(_scan_dxf_preflight(dxf_path, compute_sha256=False))


def _read_sanitized_copy(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
    _audit_out: list[bool] | None = None,
) -> tuple[Drawing, bool, int] | None:
    """Stream-repair encoding/line-pairing into a temp copy and read strictly as clean UTF-8."""
    preflight = (
        _preflight
        if _preflight is not None
        else _scan_dxf_preflight(dxf_path, compute_sha256=False)
    )
    if preflight.file_size > _STREAM_BYPASS_SIZE_BYTES or preflight.is_binary:
        return None
    with tempfile.TemporaryDirectory(prefix="cyelec_dxfsan_") as tmp_dir:
        san_path = Path(tmp_dir) / dxf_path.name
        if not _sanitize_dxf_to_path(dxf_path, san_path, preflight):
            return None
        try:
            doc = read_dxf(str(san_path), encoding="utf-8", errors="strict")
            if _audit_out is not None:
                _audit_out.append(True)
            return doc, True, 0
        except Exception:
            doc, auditor = ezdxf_recover.readfile(str(san_path), errors="strict")
            err_cnt = len(auditor.errors)
            if _audit_out is not None:
                _audit_out.append(err_cnt > 0)
            return doc, True, err_cnt


def _read_pass4_sanitized_fallback(
    dxf_path: Path,
    preflight: _DxfPreflight,
) -> tuple[Drawing, bool, int, bool]:
    """Pass 4 recovery: stream-sanitize (if `<= 14 MB` ASCII) and run strict/recover reads."""

    def _load_target(target_path: Path) -> tuple[Drawing, bool, int, bool]:
        try:
            return read_dxf(str(target_path), encoding="utf-8", errors="strict"), True, 0, True
        except Exception:
            try:
                doc, auditor = ezdxf_recover.readfile(str(target_path), errors="strict")
                err_cnt = len(auditor.errors)
                return doc, True, err_cnt, err_cnt > 0
            except UnicodeDecodeError:
                # Last-resort fallback for legacy encodings (cleaned downstream)
                doc, auditor = ezdxf_recover.readfile(str(target_path), errors="surrogateescape")
                err_cnt = len(auditor.errors)
                return doc, True, err_cnt, err_cnt > 0

    if preflight.file_size > _STREAM_BYPASS_SIZE_BYTES or preflight.is_binary:
        # sanitize_dxf_text_file is a guaranteed no-op; read source directly without copying >14 MB
        return _load_target(dxf_path)

    with tempfile.TemporaryDirectory(prefix="cyelec_dxfsan_") as tmp_dir:
        san_path = Path(tmp_dir) / dxf_path.name
        was_modified = _sanitize_dxf_to_path(dxf_path, san_path, preflight)
        return _load_target(san_path if was_modified else dxf_path)


def _read_dxf_resilient_with_meta(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
) -> tuple[Drawing, bool, int, bool]:
    """Internal resilient DXF reader returning `(doc, was_recovered, recover_errs, needs_audit)`.

    `needs_audit` is `False` for:
      - Clean unrecovered strict reads (`was_recovered=False`).
      - Fresh `new_dxf("R2018")` docs constructed by `extract_clean_dxf_from_entities_section`.
      - `ezdxf_recover.readfile` results with `recover_errs == 0` (already audited cleanly).
    `needs_audit` is `True` for sanitized-copy strict reads, binary `surrogateescape` reads,
    and `ezdxf_recover.readfile` results with `recover_errs > 0`.
    """
    preflight = (
        _preflight
        if _preflight is not None
        else _scan_dxf_preflight(dxf_path, compute_sha256=False)
    )

    # Fast streaming bypass for massive (>14 MB) ASCII DXFs (avoids >60s OBJECTS/handle O(N^2)),
    # only accepted when the ENTITIES section holds real wall/polyline geometry (not bare INSERTs).
    cached_streamed_doc: Drawing | None = None
    if (
        preflight.file_size > _STREAM_BYPASS_SIZE_BYTES
        and not preflight.is_binary
        and preflight.has_entities_section
    ):
        cached_streamed_doc = extract_clean_dxf_from_entities_section(
            dxf_path, _preflight=preflight
        )
        if _count_geometric_entities(cached_streamed_doc) >= 8:
            return cached_streamed_doc, True, 1, False

    is_binary = preflight.is_binary
    primary_encoding_error = False
    try:
        legacy_enc = None if is_binary else _legacy_encoding_from_preflight(preflight)
        if legacy_enc is not None:
            return read_dxf(str(dxf_path), encoding=legacy_enc, errors="strict"), False, 0, False
        return read_dxf(str(dxf_path), errors="strict"), False, 0, False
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
        return read_dxf(str(dxf_path), errors="surrogateescape"), True, 0, True

    # Suppress verbose duplicate-handle log floods from ezdxf during recovery
    ez_logger = logging.getLogger("ezdxf")
    prev_level = ez_logger.level
    ez_logger.setLevel(logging.CRITICAL)
    tried_sanitized_copy = False
    try:
        # Fast path for encoding-only defects (e.g. Cyprus CP1253/CP1252 bytes inside R2007+ DXF):
        # repair encoding into clean UTF-8 immediately to preserve full BLOCKS/LAYERS fidelity.
        if primary_encoding_error:
            tried_sanitized_copy = True
            audit_flag: list[bool] = []
            try:
                repaired = _read_sanitized_copy(
                    dxf_path, _preflight=preflight, _audit_out=audit_flag
                )
                if repaired is not None and len(repaired[0].modelspace()) > 0:
                    needs_audit = audit_flag[-1] if audit_flag else True
                    return repaired[0], repaired[1], repaired[2], needs_audit
            except Exception as enc_rec_exc:
                _logger.debug(
                    "Encoding-repaired ezdxf read failed on '%s': %s", dxf_path.name, enc_rec_exc
                )

        # Pass 2: Try ezdxf.recover directly (preserves BLOCKS/INSERTs/POLYLINEs/MLINEs).
        # If strict UTF-8 fails due to legacy bytes, repair encoding first (once!) or recover with
        # surrogateescape (cleaned downstream via clean_utf8_text) BEFORE dropping BLOCKS in Pass 3!
        try:
            doc, auditor = ezdxf_recover.readfile(str(dxf_path), errors="strict")
            if len(doc.modelspace()) > 0:
                err_cnt = len(auditor.errors)
                return doc, True, err_cnt, err_cnt > 0
        except UnicodeDecodeError as rec_enc_exc:
            _logger.debug(
                "Strict ezdxf.recover hit legacy bytes on '%s': %s", dxf_path.name, rec_enc_exc
            )
            if not tried_sanitized_copy:
                tried_sanitized_copy = True
                audit_flag = []
                try:
                    repaired = _read_sanitized_copy(
                        dxf_path, _preflight=preflight, _audit_out=audit_flag
                    )
                    if repaired is not None and len(repaired[0].modelspace()) > 0:
                        needs_audit = audit_flag[-1] if audit_flag else True
                        return repaired[0], repaired[1], repaired[2], needs_audit
                except Exception as san_exc:
                    _logger.debug("Sanitized copy retry failed on '%s': %s", dxf_path.name, san_exc)
            try:
                doc, auditor = ezdxf_recover.readfile(str(dxf_path), errors="surrogateescape")
                if len(doc.modelspace()) > 0:
                    err_cnt = len(auditor.errors)
                    return doc, True, err_cnt, err_cnt > 0
            except Exception as sur_exc:
                _logger.debug(
                    "Surrogateescape ezdxf.recover failed on '%s': %s", dxf_path.name, sur_exc
                )
        except Exception as recover_exc:
            _logger.debug("Direct ezdxf.recover failed on '%s': %s", dxf_path.name, recover_exc)

        # Pass 3: Self-synchronizing ENTITIES-section streaming extractor (handles invalid handles &
        # malformed BLOCKS/POLYLINEs emitted by LibreDWG without hanging)
        if not is_binary and preflight.has_entities_section:
            try:
                streamed = (
                    cached_streamed_doc
                    if cached_streamed_doc is not None
                    else extract_clean_dxf_from_entities_section(dxf_path, _preflight=preflight)
                )
                if len(streamed.modelspace()) > 0:
                    return streamed, True, 1, False
            except Exception as stream_exc:
                _logger.debug("Streaming DXF extract failed on '%s': %s", dxf_path.name, stream_exc)

        # Pass 4: Sanitize a temporary copy (encoding, stray newlines, missing EOF) & retry
        return _read_pass4_sanitized_fallback(dxf_path, preflight)
    finally:
        ez_logger.setLevel(prev_level)


def read_dxf_resilient(
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
) -> tuple[Drawing, bool, int]:
    """Read a DXF via ezdxf, falling back to streaming/sanitized recovery on malformed exports.

    Uses `errors="strict"` on primary/recovery reads so non-UTF-8 Cyprus CP1253 / CP1252 bytes
    inside R2007+ DXFs trigger clean encoding repair rather than injecting `surrogateescape`
    code points (`\\udc80`..`\\udcff`) that crash Pydantic JSON serialization.

    Returns `(doc, was_recovered, recover_error_count)`.
    """
    doc, was_recovered, recover_errs, _needs_audit = _read_dxf_resilient_with_meta(
        dxf_path, _preflight=_preflight
    )
    return doc, was_recovered, recover_errs


def inspect_dxf_proxy_and_underlay_diagnostics(
    doc: Drawing,
    dxf_path: Path,
    *,
    _preflight: _DxfPreflight | None = None,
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

    # Also reuse/scan raw ASCII DXF proxy count in case streaming stripped proxy records
    # (or proxies live in Paper Space layouts skipped above).
    if proxy_count == 0:
        if _preflight is not None:
            if not _preflight.is_binary and _preflight.file_size <= _STREAM_BYPASS_SIZE_BYTES:
                proxy_count = _preflight.raw_proxy_count
        elif dxf_path.is_file() and dxf_path.stat().st_size <= _STREAM_BYPASS_SIZE_BYTES:
            pf = _scan_dxf_preflight(dxf_path, compute_sha256=False)
            if not pf.is_binary:
                proxy_count = pf.raw_proxy_count

    return proxy_count, sorted(underlays)
