"""Sandboxed persistent ``libtesseract`` OCR worker process.

Spawned on demand with stripped environment variables and OS resource limits
(``RLIMIT_AS``, ``RLIMIT_CPU``, ``RLIMIT_FSIZE``) so untrusted blueprint images
are processed out-of-process while loading the ``eng+ell`` LSTM weights only
once per floorplan instead of once per OCR crop.

Wire protocol (binary framed over stdin/stdout):
- Request:  ``<IIII`` header ``(width, height, bpp, psm)`` + ``width * height * bpp`` raw bytes.
            A header with ``width == 0`` signals clean shutdown.
- Response: ``<I`` length ``n`` + ``n`` UTF-8 TSV bytes (including the standard
            Tesseract TSV header line).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import resource
import struct
import sys

_TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\t"
    "left\ttop\twidth\theight\tconf\ttext\n"
)
_REQ_HDR = struct.Struct("<IIII")
_RESP_HDR = struct.Struct("<I")


def _apply_rlimits() -> None:
    """Apply tight OS memory, CPU, file-size and FD caps before loading libtesseract."""
    caps: tuple[tuple[int, int], ...] = (
        (resource.RLIMIT_AS, 768 * 1024 * 1024),
        (resource.RLIMIT_CPU, 60),
        (resource.RLIMIT_FSIZE, 50 * 1024 * 1024),
        (resource.RLIMIT_NOFILE, 128),
    )
    for res, limit in caps:
        try:
            soft, hard = resource.getrlimit(res)
            target = limit if hard == resource.RLIM_INFINITY else min(limit, hard)
            if soft == resource.RLIM_INFINITY or soft > target:
                resource.setrlimit(res, (target, hard))
        except (OSError, ValueError):
            continue


def _read_exact(stream: object, n: int) -> bytes | None:
    read = getattr(stream, "read", None)
    if read is None:
        return None
    buf = bytearray()
    while len(buf) < n:
        chunk = read(n - len(buf))
        if not chunk:
            return None
        buf.extend(chunk)
    return bytes(buf)


def _load_libtesseract() -> ctypes.CDLL | None:
    lib_name = ctypes.util.find_library("tesseract")
    if not lib_name:
        return None
    try:
        lib = ctypes.CDLL(lib_name)
        lib.TessBaseAPICreate.restype = ctypes.c_void_p
        lib.TessBaseAPIInit3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
        lib.TessBaseAPIInit3.restype = ctypes.c_int
        lib.TessBaseAPISetPageSegMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.TessBaseAPISetImage.argtypes = [
            ctypes.c_void_p,
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
        ]
        lib.TessBaseAPIGetTsvText.argtypes = [ctypes.c_void_p, ctypes.c_int]
        lib.TessBaseAPIGetTsvText.restype = ctypes.c_void_p
        lib.TessDeleteText.argtypes = [ctypes.c_void_p]
        lib.TessBaseAPIDelete.argtypes = [ctypes.c_void_p]
        return lib
    except (OSError, AttributeError):
        return None


def main(langs: str = "eng+ell") -> int:
    _apply_rlimits()
    lib = _load_libtesseract()
    if lib is None:
        return 2
    api = lib.TessBaseAPICreate()
    if not api:
        return 3
    try:
        if lib.TessBaseAPIInit3(api, None, langs.encode("utf-8")) != 0:
            return 4
        stdin = sys.stdin.buffer
        stdout = sys.stdout.buffer
        # Signal readiness with a 4-byte zero handshake
        stdout.write(_RESP_HDR.pack(0))
        stdout.flush()
        while True:
            hdr = _read_exact(stdin, _REQ_HDR.size)
            if hdr is None:
                break
            w, h, bpp, psm = _REQ_HDR.unpack(hdr)
            if w == 0 or h == 0 or bpp not in (1, 3):
                break
            nbytes = w * h * bpp
            if nbytes > 64 * 1024 * 1024:
                break
            raw = _read_exact(stdin, nbytes)
            if raw is None:
                break
            lib.TessBaseAPISetPageSegMode(api, int(psm))
            lib.TessBaseAPISetImage(api, raw, int(w), int(h), int(bpp), int(w * bpp))
            ptr = lib.TessBaseAPIGetTsvText(api, 0)
            body = ""
            if ptr:
                try:
                    body = ctypes.string_at(ptr).decode("utf-8", errors="replace")
                finally:
                    lib.TessDeleteText(ptr)
            payload = (_TSV_HEADER + body).encode("utf-8")
            stdout.write(_RESP_HDR.pack(len(payload)))
            stdout.write(payload)
            stdout.flush()
    finally:
        lib.TessBaseAPIDelete(api)
    return 0


if __name__ == "__main__":
    arg_langs = sys.argv[1] if len(sys.argv) > 1 else "eng+ell"
    raise SystemExit(main(arg_langs))
