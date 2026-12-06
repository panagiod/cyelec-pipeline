"""UTF-8 surrogate recovery & mixed CAD codepage sanitization for Cyprus/EU engineering files."""

from __future__ import annotations

import enum
import itertools
import math
import re
import threading
import types
import weakref
from collections import deque
from collections.abc import Collection, Sequence
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import (
    Annotated,
    Any,
    ForwardRef,
    Generic,
    Literal,
    NamedTuple,
    Union,
    get_args,
    get_origin,
)
from uuid import UUID

from annotated_types import Ge, Gt, Interval, Le, Len, Lt, MaxLen, MinLen, MultipleOf
from pydantic import AliasChoices, AliasPath, BaseModel
from pydantic.types import AllowInfNan, Strict

_XML_ILLEGAL_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]+")
_UTF16_SURROGATE_PAIR_RE = re.compile(r"[\ud800-\udbff][\udc00-\udfff]")
_SURROGATEESCAPE_RUN_RE = re.compile(r"[\udc80-\udcff]+")
_LONE_SURROGATE_RE = re.compile(r"[\ud800-\udfff]+")
# Single-character (no trailing '+') search patterns trigger CPython sre's fast charset scan.
_DIRTY_TEXT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff]")
_SEARCH_DIRTY_TEXT = _DIRTY_TEXT_RE.search
_SURROGATE_CHAR_RE = re.compile(r"[\ud800-\udfff]")
_SEARCH_SURROGATE = _SURROGATE_CHAR_RE.search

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

    match = _SEARCH_DIRTY_TEXT(text)
    if match is None:
        return text

    if text.isascii() or (
        ord(match.group(0)) < 0xD800 and _SEARCH_SURROGATE(text, match.end()) is None
    ):
        return _XML_ILLEGAL_CTRL_RE.sub("", text)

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


_PURE_SCALAR_TYPES: frozenset[type[Any]] = frozenset(
    {
        int,
        float,
        bool,
        type(None),
        bytes,
        bytearray,
        complex,
        Decimal,
        UUID,
        date,
        datetime,
        time,
        timedelta,
    }
)
_SAFE_META_TYPES: tuple[type[Any], ...] = (
    Gt,
    Ge,
    Lt,
    Le,
    Interval,
    MultipleOf,
    MinLen,
    MaxLen,
    Len,
    Strict,
    AllowInfNan,
)
_SAFE_META_TYPE_IDS: frozenset[int] = frozenset(id(t) for t in _SAFE_META_TYPES)

_MAX_ANN_DEPTH = 64
_MAX_RESOLVE_RETRIES = 3
_BASE_GET_PYDANTIC_CORE_SCHEMA: Any = getattr(
    BaseModel.__get_pydantic_core_schema__, "__func__", None
)

_FieldSnapshot = tuple[str, Any, tuple[Any, ...]]
_MetaSignature = tuple[tuple[bool, str, str], ...]
_AnnSignature = tuple[Any, ...]
_FAST_GENERIC_ORIGINS: frozenset[type[Any]] = frozenset({list, dict, tuple, set, frozenset})
_FAST_LEAF_SIGS: dict[type[Any], _AnnSignature] = {
    t: ("btype", id(t))
    for t in (_PURE_SCALAR_TYPES | {str, list, dict, tuple, set, frozenset, types.UnionType})
}
_DEPTH_LIMIT_SIG: _AnnSignature = ("depth_limit",)
_NONE_MISSING_SIG: _AnnSignature = ("none_missing",)
_ELLIPSIS_SIG: _AnnSignature = ("ellipsis",)
_TYPING_UNION_SIG: _AnnSignature = ("typing_union",)
_CYCLE_SIG: _AnnSignature = ("cycle",)
_ANNOTATED_EMPTY_SIG: _AnnSignature = ("annotated_empty",)
_ModelFingerprint = tuple[
    bool,
    str | None,
    bool,
    bool,
    tuple[tuple[str, _AnnSignature, _MetaSignature], ...],
]
_SanitizePlan = tuple[tuple[str, ...], bool]
_FpCache = dict[int, tuple[type[BaseModel], _ModelFingerprint]]
_DepMap = dict[int, tuple[type[BaseModel], _ModelFingerprint]]
_MISSING: Any = object()


class _CachedModelPlan(NamedTuple):
    """Weak-reference-safe cached per-field traversal plan for a Pydantic BaseModel subclass.

    Stores only strong-ref-free structural signatures (using ``weakref.ref`` for non-scalar
    types so recycled memory addresses never collide) and ``weakref.ref`` links to visited
    nested models, allowing dynamic subclasses to be garbage-collected cleanly.
    """

    plan: _SanitizePlan
    fingerprint: _ModelFingerprint
    deps: tuple[tuple[weakref.ref[type[BaseModel]], _ModelFingerprint], ...]


class _IdentityWeakModelCache:
    """Thread-safe weak model cache keyed strictly by object identity (``id(cls)``).

    Unlike ``weakref.WeakKeyDictionary``, lookups, inserts, and GC evictions never invoke
    custom metaclass ``__hash__``, ``__eq__``, or ``__bool__``. Uses callback-bound weakrefs
    (separate from CPython's callback-free singleton weakref used in ``_type_signature``) and
    verifies ``slot[0] is dead_ref`` on eviction so a reused ``id(cls)`` is never evicted.
    """

    __slots__ = ("_entries", "_lock")

    def __init__(self, lock: threading.RLock) -> None:
        self._entries: dict[int, tuple[weakref.ref[type[BaseModel]], _CachedModelPlan]] = {}
        self._lock = lock

    def get(
        self,
        cls: type[BaseModel],
        default: _CachedModelPlan | None = None,
    ) -> _CachedModelPlan | None:
        with self._lock:
            slot = self._entries.get(id(cls))
            if slot is not None and slot[0]() is cls:
                return slot[1]
            return default

    def __getitem__(self, cls: type[BaseModel]) -> _CachedModelPlan:
        with self._lock:
            slot = self._entries.get(id(cls))
            if slot is not None and slot[0]() is cls:
                return slot[1]
        raise KeyError(cls)

    def __setitem__(self, cls: type[BaseModel], value: _CachedModelPlan) -> None:
        cls_id = id(cls)
        entries = self._entries
        lock = self._lock
        with lock:
            existing = entries.get(cls_id)
            if existing is not None and existing[0]() is cls:
                entries[cls_id] = (existing[0], value)
                return

            def _evict(dead_ref: weakref.ref[type[BaseModel]]) -> None:
                with lock:
                    slot = entries.get(cls_id)
                    if slot is not None and slot[0] is dead_ref:
                        del entries[cls_id]

            try:
                ref: weakref.ref[type[BaseModel]] = weakref.ref(cls, _evict)
            except TypeError:
                return
            entries[cls_id] = (ref, value)

    def __contains__(self, cls: object) -> bool:
        with self._lock:
            slot = self._entries.get(id(cls))
            return slot is not None and slot[0]() is cls

    def pop(self, cls: type[BaseModel], default: Any = _MISSING) -> Any:
        cls_id = id(cls)
        with self._lock:
            slot = self._entries.get(cls_id)
            if slot is not None and slot[0]() is cls:
                del self._entries[cls_id]
                return slot[1]
        if default is _MISSING:
            raise KeyError(cls)
        return default

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def __len__(self) -> int:
        with self._lock:
            return sum(1 for ref, _ in self._entries.values() if ref() is not None)


_MODEL_PLAN_LOCK = threading.RLock()
_MODEL_PLAN_CACHE = _IdentityWeakModelCache(_MODEL_PLAN_LOCK)


def _is_safe_meta_item(item: Any) -> bool:
    """Return True only when an annotation metadata item is an exact pinned pure bound type."""
    return id(type(item)) in _SAFE_META_TYPE_IDS


def _is_safe_metadata(metadata: Sequence[Any]) -> bool:
    """Return True only when every annotation metadata item is a pure, non-transforming bound."""
    return all(_is_safe_meta_item(item) for item in metadata)


def _meta_signature(metadata: Sequence[Any]) -> _MetaSignature:
    """Build a strong-ref-free, address-reuse-proof signature for field/Annotated metadata."""
    if not metadata:
        return ()
    return tuple(
        (_is_safe_meta_item(item), type(item).__module__, type(item).__qualname__)
        for item in metadata
    )


def _model_has_validators(cls: type[BaseModel]) -> bool:
    """Return True if ``cls`` defines any Pydantic field/model validators."""
    decs = getattr(cls, "__pydantic_decorators__", None)
    if decs is None:
        return True
    return bool(
        decs.validators or decs.field_validators or decs.root_validators or decs.model_validators
    )


def _model_has_custom_core_schema(cls: type[BaseModel]) -> bool:
    """Return True if ``cls`` overrides ``BaseModel.__get_pydantic_core_schema__``."""
    if _BASE_GET_PYDANTIC_CORE_SCHEMA is None:
        return True
    try:
        method = getattr(cls, "__get_pydantic_core_schema__", None)
        return getattr(method, "__func__", None) is not _BASE_GET_PYDANTIC_CORE_SCHEMA
    except Exception:
        return True


def _int_enum_has_custom_core_schema(ann: type[Any]) -> bool:
    """Return True if an ``IntEnum`` exposes custom Pydantic schema or validator hooks."""
    try:
        return (
            getattr(ann, "__get_pydantic_core_schema__", None) is not None
            or getattr(ann, "__get_validators__", None) is not None
        )
    except Exception:
        return True


def _is_pure_int_enum(ann: type[Any]) -> bool:
    return (
        issubclass(ann, enum.IntEnum)
        and not issubclass(ann, str)
        and not _int_enum_has_custom_core_schema(ann)
    )


def _type_signature(ann: type[Any]) -> _AnnSignature:
    """Return a strong-ref-free, address-reuse-proof signature for a type object.

    Places ``id(ann)`` before ``weakref.ref(ann)`` so distinct live types short-circuit
    without invoking custom metaclass ``__eq__``, while a recycled address after GC always
    compares unequal because a dead ``weakref.ref`` never equals a live ``weakref.ref``.
    Encodes ``IntEnum`` custom schema hooks so dynamic attach/detach invalidates caches.
    """
    if type(ann) is type:
        fast = _FAST_LEAF_SIGS.get(ann)
        if fast is not None:
            return fast
    if issubclass(ann, enum.IntEnum):
        has_custom_cs = _int_enum_has_custom_core_schema(ann)
        try:
            return ("wtype_ie", id(ann), weakref.ref(ann), has_custom_cs)
        except TypeError:
            return ("btype_ie", ann.__module__, ann.__qualname__, id(ann), has_custom_cs)
    try:
        return ("wtype", id(ann), weakref.ref(ann))
    except TypeError:
        return ("btype", ann.__module__, ann.__qualname__, id(ann))


def _literal_arg_signature(lit: Any) -> _AnnSignature:
    """Return a reflexive, strong-ref-free signature for a single ``Literal`` argument."""
    lit_type = type(lit)
    type_sig = _type_signature(lit_type)
    if (
        lit_type is bool
        or lit_type is int
        or lit_type is bytes
        or lit_type is str
        or lit_type is type(None)
    ):
        return ("lit", type_sig, lit)
    if lit_type is float:
        return ("lit_f", type_sig, "nan" if math.isnan(lit) else lit)
    if lit_type is complex:
        real_key: str | float = "nan" if math.isnan(lit.real) else lit.real
        imag_key: str | float = "nan" if math.isnan(lit.imag) else lit.imag
        return ("lit_c", type_sig, real_key, imag_key)
    if lit_type is Decimal:
        return ("lit_d", type_sig, "nan" if lit.is_nan() else str(lit))
    if _is_pure_int_enum(lit_type):
        return ("lit_ie", type_sig, int.__int__(lit))
    if type(lit_type) is type and lit_type in _PURE_SCALAR_TYPES:
        return ("lit_sc", type_sig)
    return ("lit_unsafe", type_sig)


def _extract_origin_args(ann: Any, ann_type: type[Any]) -> tuple[Any, tuple[Any, ...]]:
    """Fast-path origin/args extraction matching ``typing.get_origin`` / ``typing.get_args``."""
    if ann_type is types.UnionType:
        return types.UnionType, ann.__args__
    if ann_type is types.GenericAlias:
        origin = ann.__origin__
        if type(origin) is type and origin in _FAST_GENERIC_ORIGINS:
            return origin, ann.__args__
    origin = get_origin(ann)
    return (None, ()) if origin is None else (origin, get_args(ann))


def _ann_signature(ann: Any, seen_ids: set[int], depth: int = 0) -> _AnnSignature:
    """Return a cycle-safe, strong-ref-free structural signature for a field annotation."""
    if depth >= _MAX_ANN_DEPTH:
        return _DEPTH_LIMIT_SIG
    ann_type = type(ann)
    if ann_type is type:
        fast = _FAST_LEAF_SIGS.get(ann)
        if fast is not None:
            return fast
    if ann is None:
        return _NONE_MISSING_SIG
    if ann is Ellipsis:
        return _ELLIPSIS_SIG
    if ann is Union:
        return _TYPING_UNION_SIG
    if ann_type is str:
        return ("str_ann", ann)
    if isinstance(ann, ForwardRef):
        return ("fwd", ann.__forward_arg__, ann.__forward_module__)
    if isinstance(ann, type) and ann is not Generic:
        return _type_signature(ann)
    origin, args = _extract_origin_args(ann, ann_type)
    if origin is None:
        return ("other", ann_type.__module__, ann_type.__qualname__)
    aid = id(ann)
    if aid in seen_ids:
        return _CYCLE_SIG
    seen_ids.add(aid)
    try:
        if origin is Literal:
            return ("literal", tuple(_literal_arg_signature(a) for a in args))
        if origin is Annotated:
            if not args:
                return _ANNOTATED_EMPTY_SIG
            return (
                "annotated",
                _ann_signature(args[0], seen_ids, depth + 1),
                _meta_signature(args[1:]),
            )
        return (
            "generic",
            _ann_signature(origin, seen_ids, depth + 1),
            tuple(_ann_signature(a, seen_ids, depth + 1) for a in args),
        )
    finally:
        seen_ids.remove(aid)


def _snapshot_fields(cls: type[BaseModel]) -> tuple[_FieldSnapshot, ...]:
    """Snapshot ``(name, annotation, metadata_tuple)`` for each declared field of ``cls``."""
    return tuple(
        (fname, finfo.annotation, tuple(finfo.metadata))
        for fname, finfo in tuple(cls.model_fields.items())
    )


def _extra_config_key(extra_cfg: Any) -> str | None:
    return (
        extra_cfg if type(extra_cfg) is str or extra_cfg is None else type(extra_cfg).__qualname__
    )


def _is_extra_allow(extra_cfg: Any) -> bool:
    return type(extra_cfg) is str and extra_cfg == "allow"


def _build_model_fingerprint(
    is_complete: bool,
    extra_cfg: Any,
    has_validators: bool,
    has_custom_cs: bool,
    fields: Sequence[_FieldSnapshot],
) -> _ModelFingerprint:
    """Build a strong-ref-free structural signature from a pre-snapshotted model state."""
    seen_ids: set[int] = set()
    field_sig = tuple(
        (
            fname,
            _FAST_LEAF_SIGS[f_ann]
            if type(f_ann) is type and f_ann in _FAST_LEAF_SIGS
            else _ann_signature(f_ann, seen_ids),
            _meta_signature(f_meta) if f_meta else (),
        )
        for fname, f_ann, f_meta in fields
    )
    return (is_complete, _extra_config_key(extra_cfg), has_validators, has_custom_cs, field_sig)


def _snapshot_model_state(
    cls: type[BaseModel],
) -> tuple[bool, bool, bool, bool, tuple[_FieldSnapshot, ...], _ModelFingerprint]:
    """Capture model flags, field snapshots, and matching structural fingerprint together."""
    is_complete = bool(getattr(cls, "__pydantic_complete__", False))
    extra_cfg = cls.model_config.get("extra")
    has_validators = _model_has_validators(cls)
    has_custom_cs = _model_has_custom_core_schema(cls)
    fields = _snapshot_fields(cls)
    fp = _build_model_fingerprint(is_complete, extra_cfg, has_validators, has_custom_cs, fields)
    return is_complete, _is_extra_allow(extra_cfg), has_validators, has_custom_cs, fields, fp


def _model_fingerprint(cls: type[BaseModel]) -> _ModelFingerprint:
    """Build a strong-ref-free structural fingerprint invalidated by ``model_rebuild``."""
    seen_ids: set[int] = set()
    field_sig_list: list[tuple[str, _AnnSignature, _MetaSignature]] = []
    for fname, finfo in tuple(cls.model_fields.items()):
        f_ann = finfo.annotation
        if type(f_ann) is type:
            ann_sig = _FAST_LEAF_SIGS.get(f_ann)
            if ann_sig is None:
                ann_sig = _ann_signature(f_ann, seen_ids)
        else:
            ann_sig = _ann_signature(f_ann, seen_ids)
        f_meta = finfo.metadata
        field_sig_list.append((fname, ann_sig, _meta_signature(f_meta) if f_meta else ()))
    return (
        bool(getattr(cls, "__pydantic_complete__", False)),
        _extra_config_key(cls.model_config.get("extra")),
        _model_has_validators(cls),
        _model_has_custom_core_schema(cls),
        tuple(field_sig_list),
    )


def _get_fingerprint(
    cls: type[BaseModel],
    fp_cache: _FpCache | None,
) -> _ModelFingerprint:
    if fp_cache is None:
        return _model_fingerprint(cls)
    cls_id = id(cls)
    cached = fp_cache.get(cls_id)
    if cached is not None and cached[0] is cls:
        return cached[1]
    fp = _model_fingerprint(cls)
    fp_cache[cls_id] = (cls, fp)
    return fp


def _is_cached_plan_valid(
    cls: type[BaseModel],
    entry: _CachedModelPlan,
    fp_cache: _FpCache | None = None,
) -> bool:
    if _get_fingerprint(cls, fp_cache) != entry.fingerprint:
        return False
    for dep_ref, dep_fp in entry.deps:
        dep_cls = dep_ref()
        if dep_cls is None or dep_cls.__subclasses__():
            return False
        if _get_fingerprint(dep_cls, fp_cache) != dep_fp:
            return False
    return True


def _inspect_leaf_annotation(
    ann: Any,
    model_queue: deque[type[BaseModel]],
    seen_models: set[int],
) -> tuple[bool, bool]:
    """Classify a non-generic annotation; return ``(may_contain_str, transient_subclass)``."""
    if not isinstance(ann, type):
        return True, False
    if (type(ann) is type and ann in _PURE_SCALAR_TYPES) or _is_pure_int_enum(ann):
        return False, False
    if issubclass(ann, BaseModel):
        if ann is BaseModel:
            return True, False
        if ann.__subclasses__():
            return True, True
        ann_id = id(ann)
        if ann_id not in seen_models:
            seen_models.add(ann_id)
            model_queue.append(ann)
        return False, False
    return True, False


def _ann_may_contain_str(
    root_ann: Any,
    model_queue: deque[type[BaseModel]],
    seen_models: set[int],
) -> tuple[bool, bool]:
    """Conservatively check a single field annotation via iterative worklist."""
    stack: list[tuple[Any, int]] = [(root_ann, 0)]
    while stack:
        ann, depth = stack.pop()
        if ann is None or depth >= _MAX_ANN_DEPTH:
            return True, False
        origin = get_origin(ann)
        if origin is None:
            may_str, transient = _inspect_leaf_annotation(ann, model_queue, seen_models)
            if may_str:
                return True, transient
            continue
        args = get_args(ann)
        next_depth = depth + 1
        if origin is Annotated:
            if not args or not _is_safe_metadata(args[1:]):
                return True, False
            stack.append((args[0], next_depth))
        elif origin is Literal:
            if not args:
                return True, False
            for lit in args:
                lit_type = type(lit)
                if not (
                    (type(lit_type) is type and lit_type in _PURE_SCALAR_TYPES)
                    or _is_pure_int_enum(lit_type)
                ):
                    return True, False
        elif origin is Union or origin is types.UnionType:
            if not args:
                return True, False
            stack.extend((arg, next_depth) for arg in args)
        elif origin is list or origin is set or origin is frozenset:
            if len(args) != 1:
                return True, False
            stack.append((args[0], next_depth))
        elif origin is dict:
            if len(args) != 2:
                return True, False
            stack.append((args[0], next_depth))
            stack.append((args[1], next_depth))
        elif origin is tuple:
            # Both bare typing.Tuple and tuple[()] yield origin=tuple, args=(); stay conservative.
            if not args:
                return True, False
            if len(args) == 2 and args[1] is Ellipsis:
                stack.append((args[0], next_depth))
            else:
                stack.extend((arg, next_depth) for arg in args)
        else:
            return True, False
    return False, False


def _merge_dep_fingerprints(
    local_deps: _DepMap,
    deps_out: _DepMap,
) -> bool:
    """Merge per-field dependency fingerprints into ``deps_out``; return False on conflict."""
    for dep_id, item in local_deps.items():
        existing = deps_out.get(dep_id)
        if existing is None:
            deps_out[dep_id] = item
        elif existing[0] is not item[0] or existing[1] != item[1]:
            return False
    return True


def _field_may_contain_str(
    root_ann: Any,
    root_metadata: Sequence[Any],
    deps_out: _DepMap,
) -> tuple[bool, bool, bool]:
    """Iterative BFS checking whether a field can transitively reach any ``str``.

    Returns ``(may_contain_str, transient_subclass, raced)``. Starts with an empty
    ``seen_models`` set per field so self-loops and mutual recursion (``A <-> B``) always
    inspect all fields of every reachable class without cache poisoning. Snapshots each
    nested model's fingerprint before scanning its fields and records visited dependencies
    on both ``False`` and ``True`` exits so nested ``str -> int`` reverts invalidate cleanly.
    """
    if not _is_safe_metadata(root_metadata):
        return True, False, False
    model_queue: deque[type[BaseModel]] = deque()
    seen_models: set[int] = set()
    may_str, transient = _ann_may_contain_str(root_ann, model_queue, seen_models)
    if may_str:
        return True, transient, False

    local_deps: _DepMap = {}
    while model_queue:
        nested = model_queue.popleft()
        is_complete, allow_extra, has_val, has_cs, nested_fields, nested_fp = (
            _snapshot_model_state(nested)
        )
        local_deps[id(nested)] = (nested, nested_fp)
        if not is_complete or allow_extra or has_val or has_cs:
            return True, False, not _merge_dep_fingerprints(local_deps, deps_out)
        for _fname, f_ann, f_meta in nested_fields:
            if not _is_safe_metadata(f_meta):
                return True, False, not _merge_dep_fingerprints(local_deps, deps_out)
            may_str, transient = _ann_may_contain_str(f_ann, model_queue, seen_models)
            if may_str:
                return True, transient, not _merge_dep_fingerprints(local_deps, deps_out)

    return False, False, not _merge_dep_fingerprints(local_deps, deps_out)


def _resolve_plan(
    cls: type[BaseModel],
    fp_cache: _FpCache | None = None,
) -> _SanitizePlan:
    """Return ``(fields_to_walk, allow_extra)`` for ``cls`` using a thread-safe cache."""
    if (
        cls is BaseModel
        or not getattr(cls, "__pydantic_complete__", False)
        or _model_has_validators(cls)
        or _model_has_custom_core_schema(cls)
    ):
        return tuple(cls.model_fields.keys()), _is_extra_allow(cls.model_config.get("extra"))

    with _MODEL_PLAN_LOCK:
        cached = _MODEL_PLAN_CACHE.get(cls)
        if cached is not None and _is_cached_plan_valid(cls, cached, fp_cache):
            return cached.plan

    for _ in range(_MAX_RESOLVE_RETRIES):
        is_complete, allow_extra, has_val, has_cs, fields, fp_before = _snapshot_model_state(cls)
        if not is_complete or has_val or has_cs:
            return tuple(cls.model_fields.keys()), _is_extra_allow(cls.model_config.get("extra"))

        walkable: list[str] = []
        deps_map: _DepMap = {}
        any_transient = False
        raced = False
        for fname, f_ann, f_meta in fields:
            may_str, transient, field_raced = _field_may_contain_str(f_ann, f_meta, deps_map)
            if field_raced:
                raced = True
                break
            if may_str:
                walkable.append(fname)
            if transient:
                any_transient = True
        if raced:
            continue

        plan: _SanitizePlan = (tuple(walkable), allow_extra)
        entry = _CachedModelPlan(
            plan=plan,
            fingerprint=fp_before,
            deps=tuple((weakref.ref(dep_cls), dep_fp) for dep_cls, dep_fp in deps_map.values()),
        )
        with _MODEL_PLAN_LOCK:
            if _is_cached_plan_valid(cls, entry):
                if not any_transient:
                    _MODEL_PLAN_CACHE[cls] = entry
                if fp_cache is not None:
                    fp_cache[id(cls)] = (cls, fp_before)
                    fp_cache.update(deps_map)
                return plan

    return tuple(cls.model_fields.keys()), _is_extra_allow(cls.model_config.get("extra"))


def has_str_fields(cls: type[BaseModel]) -> bool:
    """Conservatively report whether ``cls`` (or any live subclass) may contain strings."""
    if (
        cls is BaseModel
        or bool(cls.__subclasses__())
        or not getattr(cls, "__pydantic_complete__", False)
        or _model_has_validators(cls)
        or _model_has_custom_core_schema(cls)
    ):
        return True
    fields_to_walk, allow_extra = _resolve_plan(cls)
    return bool(fields_to_walk) or allow_extra


def _sanitize_dict(
    val: dict[Any, Any],
    plans: dict[int, _SanitizePlan],
    fp_cache: _FpCache,
) -> Any:
    """Lazily sanitize dict keys and values, returning ``val`` verbatim when clean."""
    new_dict: dict[Any, Any] | None = None
    for idx, (k, v) in enumerate(val.items()):
        ck = _sanitize_value(k, plans, fp_cache)
        cv = _sanitize_value(v, plans, fp_cache)
        if new_dict is not None:
            new_dict[ck] = cv
        elif ck is not k or cv is not v:
            new_dict = dict(itertools.islice(val.items(), idx))
            new_dict[ck] = cv
    return new_dict if new_dict is not None else val


def _sanitize_value(
    val: Any,
    plans: dict[int, _SanitizePlan],
    fp_cache: _FpCache,
) -> Any:
    """Recursively sanitize plain ``str`` values inside Pydantic models with zero-copy fast path."""
    val_type = type(val)
    if val_type is str:
        return clean_utf8_text(val)
    if isinstance(val, BaseModel):
        return _sanitize_model(val, plans, fp_cache, None)
    if val_type is list:
        new_list: list[Any] | None = None
        for idx, item in enumerate(val):
            cleaned_item = _sanitize_value(item, plans, fp_cache)
            if new_list is not None:
                new_list.append(cleaned_item)
            elif cleaned_item is not item:
                new_list = val[:idx]
                new_list.append(cleaned_item)
        return new_list if new_list is not None else val
    if val_type is tuple:
        new_items: list[Any] | None = None
        for idx, item in enumerate(val):
            cleaned_item = _sanitize_value(item, plans, fp_cache)
            if new_items is not None:
                new_items.append(cleaned_item)
            elif cleaned_item is not item:
                new_items = list(val[:idx])
                new_items.append(cleaned_item)
        return tuple(new_items) if new_items is not None else val
    if val_type is dict:
        return _sanitize_dict(val, plans, fp_cache)
    return val


def _add_validation_alias_keys(alias: Any, reserved: set[str]) -> None:
    """Collect top-level string keys referenced by a Pydantic ``validation_alias``."""
    stack: list[Any] = [alias]
    seen_choices: set[int] = set()
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            reserved.add(item)
        elif isinstance(item, AliasPath):
            if item.path and isinstance(item.path[0], str):
                reserved.add(item.path[0])
        elif isinstance(item, AliasChoices):
            item_id = id(item)
            if item_id not in seen_choices:
                seen_choices.add(item_id)
                stack.extend(item.choices)


def _reserved_model_keys(cls: type[BaseModel]) -> set[str]:
    """Return declared/computed field names and aliases that extra keys must not shadow."""
    reserved: set[str] = set()
    for fname, finfo in cls.model_fields.items():
        reserved.add(fname)
        if isinstance(finfo.alias, str):
            reserved.add(finfo.alias)
        if isinstance(finfo.serialization_alias, str):
            reserved.add(finfo.serialization_alias)
        if finfo.validation_alias is not None:
            _add_validation_alias_keys(finfo.validation_alias, reserved)
    for cf_name, cf_info in cls.model_computed_fields.items():
        reserved.add(cf_name)
        if isinstance(cf_info.alias, str):
            reserved.add(cf_info.alias)
    return reserved


def _sanitize_extra_dict(
    orig_extra: dict[str, Any],
    reserved_keys: set[str],
    plans: dict[int, _SanitizePlan],
    fp_cache: _FpCache,
) -> dict[str, Any]:
    """Lazily sanitize ``model.model_extra``, dropping keys colliding with declared fields."""
    new_extra: dict[str, Any] | None = None
    for idx, (ek, ev) in enumerate(orig_extra.items()):
        ck = _sanitize_value(ek, plans, fp_cache)
        cv = _sanitize_value(ev, plans, fp_cache)
        collides = isinstance(ck, str) and ck in reserved_keys
        if new_extra is None:
            if collides:
                new_extra = dict(itertools.islice(orig_extra.items(), idx))
                continue
            if ck is not ek or cv is not ev:
                new_extra = dict(itertools.islice(orig_extra.items(), idx))
                new_extra[ck] = cv
        elif not collides:
            new_extra[ck] = cv
    return new_extra if new_extra is not None else orig_extra


def _sanitize_model[T: BaseModel](
    model: T,
    plans: dict[int, _SanitizePlan],
    fp_cache: _FpCache,
    skip_fields: Collection[str] | None,
) -> T:
    cls = type(model)
    cls_id = id(cls)
    plan = plans.get(cls_id)
    if plan is None:
        plan = _resolve_plan(cls, fp_cache)
        plans[cls_id] = plan
    fields_to_walk, allow_extra = plan
    if not fields_to_walk and not allow_extra:
        return model

    updates: dict[str, Any] = {}
    for field_name in fields_to_walk:
        if skip_fields is not None and field_name in skip_fields:
            continue
        val = getattr(model, field_name)
        cleaned = _sanitize_value(val, plans, fp_cache)
        if cleaned is not val:
            updates[field_name] = cleaned

    orig_extra = model.model_extra if allow_extra else None
    cleaned_extra = (
        _sanitize_extra_dict(orig_extra, _reserved_model_keys(cls), plans, fp_cache)
        if orig_extra
        else orig_extra
    )
    extra_changed = cleaned_extra is not orig_extra

    if not updates and not extra_changed:
        return model

    copied = model.model_copy(update=updates or None)
    if extra_changed and orig_extra is not None and cleaned_extra is not None:
        object.__setattr__(copied, "__pydantic_extra__", cleaned_extra)
        old_keys = orig_extra.keys()
        new_keys = cleaned_extra.keys()
        if old_keys != new_keys:
            declared_names = cls.model_fields.keys()
            fields_set = set(copied.__pydantic_fields_set__)
            fields_set.difference_update(old_keys - declared_names)
            fields_set.update(new_keys)
            object.__setattr__(copied, "__pydantic_fields_set__", fields_set)
    return copied


def sanitize_model_utf8[T: BaseModel](
    model: T,
    *,
    skip_fields: Collection[str] | None = None,
) -> T:
    """Return ``model`` with all nested string fields guaranteed valid UTF-8 (zero-copy if clean).

    ``skip_fields`` applies strictly to top-level declared fields of ``model`` and is never
    forwarded to nested models.
    """
    return _sanitize_model(model, {}, {}, skip_fields)
