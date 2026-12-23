"""Bounded thread-safe atomic ``.dwg`` -> ``.dxf`` disk LRU cache with monkeypatch safety.

Import DAG invariant: sits strictly below ``cyelec.session_cache`` and ``cyelec.pipeline``.
"""

from __future__ import annotations

import atexit
import contextlib
import hashlib
import os
import re
import shutil
import stat
import tempfile
import threading
import types
import weakref
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

from cyelec.cache_fingerprints import compute_file_sha256
from cyelec.ingest import dwg_bridge
from cyelec.models.electrical import ReviewFlag

DEFAULT_DWG_CACHE_MAX_ENTRIES = 16
DEFAULT_DWG_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MiB hard disk budget

# Captured at import time for monkeypatch bypass checks on dwg_bridge.
_ORIG_CONVERT_DWG_TO_DXF = dwg_bridge.convert_dwg_to_dxf
_ORIG_FIND_DWG_CONVERTER = dwg_bridge.find_dwg_converter
_ORIG_RUN_CONVERTER_CMD = dwg_bridge._run_converter_cmd
_ORIG_SHUTIL_WHICH: Any = vars(dwg_bridge)["shutil"].which
_ORIG_SUBPROCESS_RUN: Any = vars(dwg_bridge)["subprocess"].run


# ---------------------------------------------------------------------------
# Bounded thread-safe atomic .dwg -> .dxf disk LRU cache
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _DwgDiskEntry:
    cached_path: Path
    size_bytes: int
    dxf_sha256: str
    inode: int
    mtime_ns: int
    ver_suffix: str
    out_ext: str
    orig_dwg_name: str
    flag: ReviewFlag


class _HashingWriter:
    """Binary stream wrapper forwarding writes while computing an incremental SHA-256 digest."""

    __slots__ = ("_dst", "_hasher", "bytes_written")

    def __init__(self, dst: BinaryIO) -> None:
        self._dst = dst
        self._hasher = hashlib.sha256()
        self.bytes_written = 0

    @property
    def name(self) -> Any:
        return self._dst.name

    def write(self, data: bytes) -> int:
        n = self._dst.write(data)
        self._hasher.update(data if n == len(data) else data[:n])
        self.bytes_written += n
        return n

    def flush(self) -> None:
        self._dst.flush()

    def hexdigest(self) -> str:
        return self._hasher.hexdigest()


@dataclass
class _SeqCounter:
    value: int = 0


_CONV_KEY_LOCK = threading.Lock()
_CONV_KEY_SEQ = _SeqCounter()
_CONV_KEY_REFS: dict[
    tuple[str, int] | tuple[str, int, int],
    tuple[weakref.ref[object], weakref.ref[object] | None, str],
] = {}


def _default_converter_key(convert_fn: Callable[..., Any]) -> str:
    """Assign a monotonic, GC-reuse-proof token for a live callable without GC callbacks."""
    if isinstance(convert_fn, types.MethodType):
        is_method = True
        self_obj: object = convert_fn.__self__
        func_obj: object = convert_fn.__func__
        ref_key: tuple[str, int] | tuple[str, int, int] = ("m", id(self_obj), id(func_obj))
    else:
        is_method = False
        self_obj = convert_fn
        func_obj = None
        ref_key = ("f", id(convert_fn))

    with _CONV_KEY_LOCK:
        existing = _CONV_KEY_REFS.get(ref_key)
        if existing is not None and existing[0]() is self_obj:
            if not is_method and existing[1] is None:
                return existing[2]
            if is_method and existing[1] is not None and existing[1]() is func_obj:
                return existing[2]
        if len(_CONV_KEY_REFS) >= 64:
            dead_keys = [
                k
                for k, (r1, r2, _) in _CONV_KEY_REFS.items()
                if r1() is None or (r2 is not None and r2() is None)
            ]
            for k in dead_keys:
                _CONV_KEY_REFS.pop(k, None)
        _CONV_KEY_SEQ.value += 1
        seq = _CONV_KEY_SEQ.value
        try:
            r1: weakref.ref[object] = weakref.ref(self_obj)
            r2: weakref.ref[object] | None = weakref.ref(func_obj) if is_method else None
        except TypeError:
            _CONV_KEY_REFS.pop(ref_key, None)
            return f"fn:u{seq}"
        token = f"fn:{seq}"
        _CONV_KEY_REFS[ref_key] = (r1, r2, token)
        return token


def _default_owned_dwg_dir() -> Path:
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"cyelec_dwg_cache_{uid}_{os.getpid()}"


def _rewrite_dwg_flag_name(flag: ReviewFlag, orig_name: str, live_name: str) -> ReviewFlag:
    if live_name == orig_name:
        return flag.model_copy()
    quoted_orig = f"'{orig_name}'"
    if quoted_orig in flag.message:
        return flag.model_copy(
            update={"message": flag.message.replace(quoted_orig, f"'{live_name}'", 1)}
        )
    if orig_name:
        pattern = re.compile(rf"(?<!\w){re.escape(orig_name)}(?!\w)")
        replaced, count = pattern.subn(lambda _m: live_name, flag.message, count=1)
        if count:
            return flag.model_copy(update={"message": replaced})
    return flag.model_copy()


def _extract_ver_suffix(dwg_path: Path, converted_dxf: Path) -> tuple[str, str]:
    out_ext = converted_dxf.suffix if converted_dxf.suffix.lower() == ".dxf" else ".dxf"
    conv_stem = converted_dxf.stem
    dwg_stem = dwg_path.stem
    if conv_stem == dwg_stem or conv_stem.lower() == dwg_stem.lower():
        return "", out_ext
    lower_prefix = f"{dwg_stem.lower()}_"
    if conv_stem.lower().startswith(lower_prefix):
        if len(conv_stem) > len(dwg_stem) and conv_stem[len(dwg_stem)] == "_":
            suffix = conv_stem[len(dwg_stem) :]
        else:
            suffix = conv_stem[len(lower_prefix) - 1 :]
        if (
            suffix.startswith("_")
            and "/" not in suffix
            and "\\" not in suffix
            and ".." not in suffix
            and len(suffix) <= 32
        ):
            return suffix, out_ext
    return "", out_ext


def _safe_unlink(path: Path) -> None:
    with contextlib.suppress(OSError):
        path.unlink(missing_ok=True)


class DwgDiskCache:
    """Bounded thread-safe SHA-256 LRU disk cache for ``.dwg -> .dxf`` conversions."""

    def __init__(
        self,
        cache_dir: Path | None = None,
        *,
        max_entries: int = DEFAULT_DWG_CACHE_MAX_ENTRIES,
        max_total_bytes: int = DEFAULT_DWG_CACHE_MAX_BYTES,
        owns_dir: bool | None = None,
    ) -> None:
        if cache_dir is None:
            resolved_dir = _default_owned_dwg_dir()
            self._owns_dir = True if owns_dir is None else owns_dir
        else:
            resolved_dir = Path(cache_dir)
            self._owns_dir = False if owns_dir is None else owns_dir
        self._cache_dir = resolved_dir
        self._max_entries = max(0, max_entries)
        self._max_total_bytes = max(0, max_total_bytes)
        self._lock = threading.Lock()
        self._entries: OrderedDict[tuple[str, str], _DwgDiskEntry] = OrderedDict()
        self._total_bytes = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @property
    def cache_dir(self) -> Path:
        return self._cache_dir

    @property
    def max_entries(self) -> int:
        return self._max_entries

    @property
    def max_total_bytes(self) -> int:
        return self._max_total_bytes

    def _ensure_cache_dir(self) -> Path:
        cdir = self._cache_dir
        if os.path.islink(cdir):
            raise OSError(f"DWG cache directory refuses symlink: {cdir}")
        if cdir.exists():
            st = os.lstat(cdir)
            if not stat.S_ISDIR(st.st_mode):
                raise OSError(f"DWG cache path is not a directory: {cdir}")
            os.chmod(cdir, 0o700)
        else:
            os.makedirs(cdir, mode=0o700, exist_ok=True)
            if os.path.islink(cdir):
                raise OSError(f"DWG cache directory refuses symlink: {cdir}")
            os.chmod(cdir, 0o700)
        return cdir

    def _open_cached_hit(
        self,
        key: tuple[str, str],
    ) -> tuple[int, _DwgDiskEntry] | None:
        open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                self._misses += 1
                return None
            if os.path.islink(self._cache_dir) or os.path.islink(entry.cached_path):
                self._entries.pop(key, None)
                self._total_bytes = max(0, self._total_bytes - entry.size_bytes)
                self._misses += 1
                return None
            fd = -1
            try:
                fd = os.open(entry.cached_path, open_flags)
                st = os.fstat(fd)
                if (
                    not stat.S_ISREG(st.st_mode)
                    or st.st_size <= 0
                    or st.st_size != entry.size_bytes
                    or st.st_ino != entry.inode
                    or st.st_mtime_ns != entry.mtime_ns
                ):
                    os.close(fd)
                    fd = -1
                    self._entries.pop(key, None)
                    self._total_bytes = max(0, self._total_bytes - entry.size_bytes)
                    _safe_unlink(entry.cached_path)
                    self._misses += 1
                    return None
            except OSError:
                if fd >= 0:
                    os.close(fd)
                self._entries.pop(key, None)
                self._total_bytes = max(0, self._total_bytes - entry.size_bytes)
                self._misses += 1
                return None
            except BaseException:
                if fd >= 0:
                    os.close(fd)
                raise
            return fd, entry

    def _sweep_untracked_dxf_locked(self, cdir: Path) -> None:
        """Reclaim oldest pre-existing untracked regular ``*.dxf`` files exceeding disk cap."""
        tracked_names = {entry.cached_path.name for entry in self._entries.values()}
        untracked: list[tuple[int, str, Path, int]] = []
        untracked_bytes = 0
        try:
            with os.scandir(cdir) as it:
                for de in it:
                    name = de.name
                    if (
                        name in tracked_names
                        or name.startswith(".tmp_")
                        or not name.lower().endswith(".dxf")
                        or de.is_symlink()
                    ):
                        continue
                    try:
                        st = de.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if not stat.S_ISREG(st.st_mode):
                        continue
                    untracked.append((st.st_mtime_ns, name, Path(de.path), st.st_size))
                    untracked_bytes += st.st_size
        except OSError:
            return
        if not untracked:
            return
        if (
            self._total_bytes + untracked_bytes <= self._max_total_bytes
            and len(self._entries) + len(untracked) <= self._max_entries
        ):
            return
        untracked.sort(key=lambda item: (item[0], item[1]))
        idx = 0
        remaining = len(untracked)
        while idx < len(untracked) and (
            self._total_bytes + untracked_bytes > self._max_total_bytes
            or len(self._entries) + remaining > self._max_entries
        ):
            _, _, victim_path, victim_size = untracked[idx]
            idx += 1
            remaining -= 1
            untracked_bytes = max(0, untracked_bytes - victim_size)
            _safe_unlink(victim_path)

    def _store_converted(
        self,
        key: tuple[str, str],
        dwg_path: Path,
        out_dxf: Path,
        flag: ReviewFlag,
    ) -> None:
        if self._max_entries <= 0 or self._max_total_bytes <= 0:
            return
        tmp_path: Path | None = None
        try:
            st = out_dxf.stat()
            if (
                not stat.S_ISREG(st.st_mode)
                or st.st_size <= 0
                or st.st_size > self._max_total_bytes
            ):
                return
            cdir = self._ensure_cache_dir()
            digest_name = hashlib.sha256(
                f"{key[0]}:{key[1]}".encode("utf-8", errors="surrogatepass")
            ).hexdigest()
            cached_path = cdir / f"{digest_name}.dxf"
            if os.path.islink(cached_path):
                return
            fd, tmp_str = tempfile.mkstemp(dir=cdir, prefix=".tmp_", suffix=".dxf")
            tmp_path = Path(tmp_str)
            try:
                dst_fh = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            with dst_fh:
                os.chmod(tmp_path, 0o600)
                hw = _HashingWriter(dst_fh)
                with out_dxf.open("rb") as src_fh:
                    shutil.copyfileobj(src_fh, hw, length=256 * 1024)
                dst_fh.flush()
                actual_size = dst_fh.tell()
                st_dst = os.fstat(dst_fh.fileno())

            if (
                actual_size <= 0
                or actual_size > self._max_total_bytes
                or hw.bytes_written != actual_size
                or st_dst.st_size != actual_size
            ):
                return

            ver_suffix, out_ext = _extract_ver_suffix(dwg_path, out_dxf)
            new_entry = _DwgDiskEntry(
                cached_path=cached_path,
                size_bytes=actual_size,
                dxf_sha256=hw.hexdigest(),
                inode=st_dst.st_ino,
                mtime_ns=st_dst.st_mtime_ns,
                ver_suffix=ver_suffix,
                out_ext=out_ext,
                orig_dwg_name=dwg_path.name,
                flag=flag.model_copy(),
            )
            with self._lock:
                if os.path.islink(cdir) or os.path.islink(cached_path):
                    return
                os.replace(tmp_path, cached_path)
                tmp_path = None
                prev = self._entries.pop(key, None)
                if prev is not None:
                    self._total_bytes = max(0, self._total_bytes - prev.size_bytes)
                self._entries[key] = new_entry
                self._total_bytes += actual_size
                while (
                    len(self._entries) > self._max_entries
                    or self._total_bytes > self._max_total_bytes
                ) and self._entries:
                    _, evicted = self._entries.popitem(last=False)
                    self._total_bytes = max(0, self._total_bytes - evicted.size_bytes)
                    self._evictions += 1
                    if evicted.cached_path != cached_path:
                        _safe_unlink(evicted.cached_path)
                self._sweep_untracked_dxf_locked(cdir)
        except OSError:
            return
        finally:
            if tmp_path is not None:
                _safe_unlink(tmp_path)

    def _copy_verified_hit(
        self,
        key: tuple[str, str],
        hit: tuple[int, _DwgDiskEntry],
        dwg_path: Path,
        out_dir: Path,
    ) -> tuple[Path, ReviewFlag] | None:
        fd, entry = hit
        dest: Path | None = None
        dest_opened = False
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            dest = out_dir / f"{dwg_path.stem}{entry.ver_suffix}{entry.out_ext}"
            src_fh = os.fdopen(fd, "rb")
            fd = -1
            with src_fh, dest.open("wb") as dst_fh:
                dest_opened = True
                hw = _HashingWriter(dst_fh)
                shutil.copyfileobj(src_fh, hw, length=256 * 1024)
                dst_fh.flush()
                copied_tell = dst_fh.tell()
                st_post = os.fstat(src_fh.fileno())
        except OSError:
            if dest is not None and dest_opened:
                _safe_unlink(dest)
            with self._lock:
                self._misses += 1
            return None
        except BaseException:
            if dest is not None and dest_opened:
                _safe_unlink(dest)
            raise
        finally:
            if fd >= 0:
                os.close(fd)

        if (
            hw.bytes_written == entry.size_bytes
            and copied_tell == entry.size_bytes
            and hw.hexdigest() == entry.dxf_sha256
            and stat.S_ISREG(st_post.st_mode)
            and st_post.st_size == entry.size_bytes
            and st_post.st_ino == entry.inode
            and st_post.st_mtime_ns == entry.mtime_ns
        ):
            rewritten = _rewrite_dwg_flag_name(entry.flag, entry.orig_dwg_name, dwg_path.name)
            with self._lock:
                if self._entries.get(key) is entry:
                    self._entries.move_to_end(key)
                self._hits += 1
            return dest, rewritten

        _safe_unlink(dest)
        with self._lock:
            if self._entries.get(key) is entry:
                self._entries.pop(key, None)
                self._total_bytes = max(0, self._total_bytes - entry.size_bytes)
                _safe_unlink(entry.cached_path)
            self._misses += 1
        return None

    def get_or_convert(
        self,
        dwg_path: Path,
        out_dir: Path,
        *,
        convert_fn: Callable[..., tuple[Path, ReviewFlag]],
        converter_key: str | None = None,
        dwg_sha256: str | None = None,
        timeout_s: float = 60.0,
    ) -> tuple[Path, ReviewFlag]:
        """Return a cached converted DXF copied into ``out_dir``, or convert & cache atomically."""
        if not dwg_path.is_file():
            return convert_fn(dwg_path, out_dir, timeout_s=timeout_s)
        try:
            sha = dwg_sha256 if dwg_sha256 is not None else compute_file_sha256(dwg_path)
        except OSError:
            return convert_fn(dwg_path, out_dir, timeout_s=timeout_s)

        eff_conv_key = (
            converter_key if converter_key is not None else _default_converter_key(convert_fn)
        )
        key = (sha, eff_conv_key)
        hit = self._open_cached_hit(key)
        if hit is not None:
            verified = self._copy_verified_hit(key, hit, dwg_path, out_dir)
            if verified is not None:
                return verified

        out_dxf, flag = convert_fn(dwg_path, out_dir, timeout_s=timeout_s)
        self._store_converted(key, dwg_path, out_dxf, flag)
        return out_dxf, flag

    def clear(self, *, remove_dir: bool = False) -> None:
        with self._lock:
            paths = [e.cached_path for e in self._entries.values()]
            self._entries.clear()
            self._total_bytes = 0
            self._hits = 0
            self._misses = 0
            self._evictions = 0
        for p in paths:
            _safe_unlink(p)
        if (
            remove_dir
            and self._owns_dir
            and self._cache_dir.exists()
            and not os.path.islink(self._cache_dir)
        ):
            shutil.rmtree(self._cache_dir, ignore_errors=True)

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": len(self._entries),
                "evictions": self._evictions,
                "total_bytes": self._total_bytes,
                "max_entries": self._max_entries,
                "max_bytes": self._max_total_bytes,
            }


def is_dwg_bridge_patched(convert_fn: Callable[..., tuple[Path, ReviewFlag]]) -> bool:
    """Return True when any DWG subprocess bridge symbol has been monkeypatched."""
    bridge_ns = vars(dwg_bridge)
    return (
        convert_fn is not _ORIG_CONVERT_DWG_TO_DXF
        or dwg_bridge.convert_dwg_to_dxf is not _ORIG_CONVERT_DWG_TO_DXF
        or dwg_bridge.find_dwg_converter is not _ORIG_FIND_DWG_CONVERTER
        or dwg_bridge._run_converter_cmd is not _ORIG_RUN_CONVERTER_CMD
        or bridge_ns["shutil"].which is not _ORIG_SHUTIL_WHICH
        or bridge_ns["subprocess"].run is not _ORIG_SUBPROCESS_RUN
    )


def resolve_dwg_converter_key() -> str | None:
    """Return a stable converter identity string for the active DWG CLI, or None if unavailable."""
    found = dwg_bridge.find_dwg_converter()
    if found is None:
        return None
    tool, exe = found
    try:
        st = Path(exe).stat()
        return f"{tool}:{exe}:{st.st_mtime_ns}:{st.st_size}"
    except OSError:
        return f"{tool}:{exe}"


# ---------------------------------------------------------------------------
# Process-global bounded caches & lifecycle helpers
# ---------------------------------------------------------------------------


@dataclass
class _GlobalDwgState:
    cache: DwgDiskCache | None = None
    env_key: str | None = None


_GLOBAL_DWG_LOCK = threading.Lock()
_GLOBAL_DWG_STATE = _GlobalDwgState()
_GLOBAL_DWG_CACHES: dict[Path, DwgDiskCache] = {}
_OWNED_DWG_DIRS: set[Path] = set()


def _cleanup_owned_dwg_caches() -> None:
    with _GLOBAL_DWG_LOCK:
        owned_paths = list(_OWNED_DWG_DIRS)
        caches = [_GLOBAL_DWG_CACHES.get(p) for p in owned_paths]
    for path, cache in zip(owned_paths, caches, strict=True):
        if cache is not None:
            cache.clear(remove_dir=True)
        elif path.exists() and not os.path.islink(path):
            shutil.rmtree(path, ignore_errors=True)


atexit.register(_cleanup_owned_dwg_caches)


def _get_global_dwg_cache() -> DwgDiskCache:
    env_raw = os.environ.get("CYELEC_DWG_CACHE_DIR", "").strip()
    env_key = env_raw or None
    with _GLOBAL_DWG_LOCK:
        if _GLOBAL_DWG_STATE.cache is not None and env_key == _GLOBAL_DWG_STATE.env_key:
            return _GLOBAL_DWG_STATE.cache
        raw_dir = Path(env_key) if env_key is not None else _default_owned_dwg_dir()
        # Normalize without dereferencing symlinks so DwgDiskCache still rejects symlink dirs.
        map_key = Path(os.path.abspath(raw_dir))
        cache = _GLOBAL_DWG_CACHES.get(map_key)
        if cache is None:
            if len(_GLOBAL_DWG_CACHES) >= 16:
                evictable = [k for k in _GLOBAL_DWG_CACHES if k not in _OWNED_DWG_DIRS]
                if evictable:
                    _GLOBAL_DWG_CACHES.pop(evictable[0], None)
            cache = DwgDiskCache(
                cache_dir=None if env_key is None else raw_dir,
                max_entries=DEFAULT_DWG_CACHE_MAX_ENTRIES,
                max_total_bytes=DEFAULT_DWG_CACHE_MAX_BYTES,
            )
            _GLOBAL_DWG_CACHES[map_key] = cache
            if env_key is None:
                _OWNED_DWG_DIRS.add(map_key)
        _GLOBAL_DWG_STATE.cache = cache
        _GLOBAL_DWG_STATE.env_key = env_key
        return cache


def get_or_convert_dwg_to_dxf(
    dwg_path: Path,
    out_dir: Path,
    *,
    convert_fn: Callable[..., tuple[Path, ReviewFlag]] = dwg_bridge.convert_dwg_to_dxf,
    dwg_sha256: str | None = None,
    timeout_s: float = 60.0,
    use_cache: bool = True,
) -> tuple[Path, ReviewFlag]:
    """Convert ``.dwg`` to ``.dxf`` into ``out_dir`` backed by the bounded SHA-256 disk LRU.

    Automatically bypasses the shared disk cache whenever ``use_cache=False`` or any
    ``dwg_bridge`` / ``subprocess.run`` / ``shutil.which`` hook is monkeypatched.
    """
    if not use_cache or is_dwg_bridge_patched(convert_fn):
        return convert_fn(dwg_path, out_dir, timeout_s=timeout_s)
    if not dwg_path.is_file():
        return convert_fn(dwg_path, out_dir, timeout_s=timeout_s)
    conv_key = resolve_dwg_converter_key()
    if conv_key is None:
        return convert_fn(dwg_path, out_dir, timeout_s=timeout_s)
    return _get_global_dwg_cache().get_or_convert(
        dwg_path,
        out_dir,
        convert_fn=convert_fn,
        converter_key=conv_key,
        dwg_sha256=dwg_sha256,
        timeout_s=timeout_s,
    )
