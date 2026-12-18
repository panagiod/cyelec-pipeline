"""Bounded thread-safe SHA-256 ingest, DWG disk, and incremental S0-S6 session caches.

Import DAG invariant: this module sits strictly below ``cyelec.pipeline``, ``cyelec.api.*``,
and ``cyelec.cli`` — it never imports any of those modules (even lazily or under TYPE_CHECKING).
"""

from __future__ import annotations

import atexit
import contextlib
import copy
import hashlib
import math
import os
import re
import shutil
import stat
import struct
import tempfile
import threading
import types
import weakref
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePath
from typing import Any, BinaryIO, Literal, cast, get_args, get_origin

import pydantic_core
from pydantic import BaseModel

from cyelec import standards_loader as _standards_loader
from cyelec.ingest import dwg_bridge
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DxfLayerMapping,
    Point2D,
)
from cyelec.models.electrical import (
    BoqRateOverrides,
    CircuitSpec,
    DesignOverrides,
    EacProjectMetadata,
    ElectricalDesignResult,
    ResidentialSystemsBrief,
    ReviewFlag,
    RoomLumenCheck,
)
from cyelec.models.spatial import (
    PlacedDevice,
    RoomWetZones,
    RoutedCircuit,
    SpatialLayoutResult,
    SwitchLeg,
)
from cyelec.spatial.router import ConduitGraphCache
from cyelec.standards_loader import StandardsBundle, load_standards, resolve_standards_dir

# ---------------------------------------------------------------------------
# Cache capacity defaults (bounded for 256 MiB /tmp tmpfs & 2 GiB Cloud Run)
# ---------------------------------------------------------------------------

DEFAULT_DWG_CACHE_MAX_ENTRIES = 16
DEFAULT_DWG_CACHE_MAX_BYTES = 32 * 1024 * 1024  # 32 MiB hard disk budget
DEFAULT_S0_FILE_MAX_ENTRIES = 16
DEFAULT_S0_MULTIFLOOR_MAX_ENTRIES = 12
DEFAULT_STAGE_CACHE_MAX_ENTRIES = 16
DEFAULT_GRAPH_POOL_MAX_ENTRIES = 8
DEFAULT_S3_MAX_VARIANTS_PER_KEY = 4

# ---------------------------------------------------------------------------
# Exhaustive DesignOverrides (43 fields) & EacProjectMetadata (22 fields) matrix
# ---------------------------------------------------------------------------

S1_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "room_type_overrides",
        "eac_profile",
    }
)

S2_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "room_ceiling_overrides_mm",
        "residential_brief",
        "meter_location_override_mm",
        "earth_pit_location_override_mm",
        "telecom_location_override_mm",
        "db_location_override_mm",
    }
)

S3_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "custom_devices",
        "moved_devices_mm",
        "deleted_device_ids",
        "device_circuit_overrides",
        "switch_group_overrides",
        "custom_sub_boards",
        "deleted_sub_board_ids",
        "board_overrides",
        "custom_circuits",
        "deleted_circuit_ids",
        "pv_capacity_kva",
    }
)

S4_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "circuit_overrides",
        "earthing_system",
        "ze_or_ra_ohm",
        "ambient_temp_c",
        "prospective_fault_current_ka",
        "min_supply_headroom_pct",
        "min_main_breaker_a",
        "containment_grouping_mode",
        "apply_corridor_grouping",
        "cpc_sizing_mode",
        "include_tt_main_rcd_s",
        "tt_main_rcd_ma",
        "mv_lv_transformer_kva",
        "standby_generator_kva",
        "circuit_tag_style",
    }
)

S5_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "boq_rate_overrides",
        "boq_pricing_mode",
        "tender_boq_blank_rates",
    }
)

S6_OVERRIDE_FIELDS: frozenset[str] = frozenset(
    {
        "room_label_overrides",
        "device_label_overrides",
        "device_rotation_overrides_deg",
        "report_language",
        "paper_size",
        "drawing_scale",
        "branding",
        "cad_layers",
        "notes",
    }
)

SPLIT_OVERRIDE_FIELDS: frozenset[str] = frozenset({"eac_metadata"})

ALL_KNOWN_OVERRIDE_FIELDS: frozenset[str] = (
    S1_OVERRIDE_FIELDS
    | S2_OVERRIDE_FIELDS
    | S3_OVERRIDE_FIELDS
    | S4_OVERRIDE_FIELDS
    | S5_OVERRIDE_FIELDS
    | S6_OVERRIDE_FIELDS
    | SPLIT_OVERRIDE_FIELDS
)

S4_EAC_METADATA_FIELDS: frozenset[str] = frozenset({"supply_connection_type"})

S6_EAC_METADATA_FIELDS: frozenset[str] = frozenset(
    {
        "district",
        "municipality",
        "sheet_plan",
        "plot_no",
        "building_permit_no",
        "owner_name",
        "eac_premises_no",
        "eac_tariff",
        "contractor_name",
        "contractor_hmy_reg",
        "contractor_kva_limit",
        "designer_hmy_reg",
        "designer_kva_limit",
        "inspection_date",
        "measured_ze_ohm",
        "measured_ra_ohm",
        "measured_main_bonding_ohm",
        "measured_supp_bonding_ohm",
        "measured_ir_mohm",
        "measured_rcd_1x_ms",
        "measured_rcd_5x_ms",
    }
)

ALL_KNOWN_EAC_METADATA_FIELDS: frozenset[str] = S4_EAC_METADATA_FIELDS | S6_EAC_METADATA_FIELDS

_BUILDING_EPHEMERAL_FIELDS: frozenset[str] = frozenset(
    {
        "source_file",
        "source_sha256",
        "floor_underlays",
        "arch_underlay_lines",
    }
)

_LAYER_MAPPING_ROLES: tuple[str, ...] = (
    "rooms",
    "walls",
    "doors",
    "windows",
    "fixtures",
    "text",
    "db",
)

_DEFAULT_OVERRIDES = DesignOverrides()
_DEFAULT_BRIEF = ResidentialSystemsBrief()
_DEFAULT_BOQ_RATES = BoqRateOverrides()

_MISSING: object = object()
_IMMUTABLE_EXACT_TYPES: frozenset[type[object]] = frozenset(
    {type(None), bool, int, float, str, bytes, Point2D}
)

# Captured at import time for monkeypatch bypass checks on dwg_bridge.
_ORIG_CONVERT_DWG_TO_DXF = dwg_bridge.convert_dwg_to_dxf
_ORIG_FIND_DWG_CONVERTER = dwg_bridge.find_dwg_converter
_ORIG_RUN_CONVERTER_CMD = dwg_bridge._run_converter_cmd
_ORIG_SHUTIL_WHICH: Any = vars(dwg_bridge)["shutil"].which
_ORIG_SUBPROCESS_RUN: Any = vars(dwg_bridge)["subprocess"].run


# ---------------------------------------------------------------------------
# Fast deep-clone isolation (skips immutable scalars & frozen Point2D)
# ---------------------------------------------------------------------------


def _clone_any(obj: Any) -> Any:
    obj_type = type(obj)
    if obj_type in _IMMUTABLE_EXACT_TYPES or isinstance(obj, Enum):
        return obj
    if obj_type is list:
        return [_clone_any(item) for item in obj]
    if obj_type is tuple:
        if len(obj) == 2 and type(obj[0]) is Point2D and type(obj[1]) is Point2D:
            return obj
        return tuple(_clone_any(item) for item in obj)
    if obj_type is dict:
        return {_clone_any(k): _clone_any(v) for k, v in obj.items()}
    if isinstance(obj, BaseModel):
        updates: dict[str, Any] = {}
        for k, v in obj.__dict__.items():
            vt = type(v)
            if vt in _IMMUTABLE_EXACT_TYPES or isinstance(v, Enum):
                continue
            cloned_v = _clone_any(v)
            if cloned_v is not v:
                updates[k] = cloned_v
        copied = obj.model_copy(update=updates) if updates else obj.model_copy()
        if updates:
            object.__setattr__(
                copied,
                "__pydantic_fields_set__",
                set(obj.__pydantic_fields_set__),
            )
        extra = obj.__pydantic_extra__
        if extra is not None:
            object.__setattr__(
                copied,
                "__pydantic_extra__",
                {ek: _clone_any(ev) for ek, ev in extra.items()},
            )
        priv = obj.__pydantic_private__
        if priv is not None:
            object.__setattr__(
                copied,
                "__pydantic_private__",
                {pk: _clone_any(pv) for pk, pv in priv.items()},
            )
        return copied
    if obj_type is set:
        return {_clone_any(item) for item in obj}
    if obj_type is frozenset:
        return frozenset(_clone_any(item) for item in obj)
    return copy.deepcopy(obj)


def deep_clone[T](obj: T) -> T:
    """Return a deeply isolated copy cloning all mutable BaseModels and containers."""
    return cast(T, _clone_any(obj))


# ---------------------------------------------------------------------------
# Canonical surrogate-, NaN/+-Inf-, -0.0-, & dict-order-safe SHA-256 hashing
# ---------------------------------------------------------------------------


def _feed_bytes(hasher: Any, tag: bytes, raw: bytes) -> None:
    hasher.update(tag)
    hasher.update(str(len(raw)).encode("ascii"))
    hasher.update(b":")
    hasher.update(raw)
    hasher.update(b";")


def _feed_str(hasher: Any, val: str, tag: bytes = b"S") -> None:
    raw = val.encode("utf-8", errors="surrogatepass")
    _feed_bytes(hasher, tag, raw)


def _feed_cycle_ref(hasher: Any, depth: int) -> None:
    hasher.update(b"CYCLE:")
    hasher.update(str(depth).encode("ascii"))
    hasher.update(b";")


def _filter_mapping_excluded(
    mapping: Mapping[Any, Any], exclude: frozenset[str] | None
) -> Mapping[Any, Any]:
    if exclude is None or not any(k in exclude for k in mapping):
        return mapping
    return {k: v for k, v in mapping.items() if k not in exclude}


def _canonical_digest_bytes(obj: Any, seen: dict[int, int]) -> bytes:
    h = hashlib.sha256()
    _feed_canonical(h, obj, seen)
    return h.digest()


def _feed_dict(hasher: Any, val: Mapping[Any, Any], seen: dict[int, int]) -> None:
    oid = id(val)
    if oid in seen:
        _feed_cycle_ref(hasher, seen[oid])
        return
    seen[oid] = len(seen)
    try:
        hasher.update(b"D")
        hasher.update(str(len(val)).encode("ascii"))
        hasher.update(b":")
        if val:
            if all(type(k) is str for k in val):
                for k in sorted(val, key=lambda s: s.encode("utf-8", errors="surrogatepass")):
                    _feed_str(hasher, k)
                    _feed_canonical(hasher, val[k], seen)
            else:
                keyed = sorted(
                    ((_canonical_digest_bytes(k, seen), k, v) for k, v in val.items()),
                    key=lambda item: item[0],
                )
                for _, k, v in keyed:
                    _feed_canonical(hasher, k, seen)
                    _feed_canonical(hasher, v, seen)
        hasher.update(b";")
    finally:
        seen.pop(oid, None)


def _feed_model(
    hasher: Any,
    val: BaseModel,
    seen: dict[int, int],
    *,
    exclude: frozenset[str] | None = None,
) -> None:
    oid = id(val)
    if oid in seen:
        _feed_cycle_ref(hasher, seen[oid])
        return
    seen[oid] = len(seen)
    try:
        cls = type(val)
        _feed_str(hasher, f"{cls.__module__}.{cls.__qualname__}", tag=b"M")
        model_fields = cls.model_fields
        for fname in sorted(model_fields.keys()):
            if exclude is not None and fname in exclude:
                continue
            _feed_str(hasher, fname, tag=b"K")
            fval = getattr(val, fname, _MISSING)
            if fval is _MISSING:
                hasher.update(b"!;")
            else:
                _feed_canonical(hasher, fval, seen)
        extra = val.model_extra
        if extra:
            filtered_extra = _filter_mapping_excluded(extra, exclude)
            if filtered_extra:
                hasher.update(b"X")
                _feed_dict(hasher, filtered_extra, seen)
        priv = getattr(val, "__pydantic_private__", None)
        if priv:
            if isinstance(priv, Mapping):
                filtered_priv = _filter_mapping_excluded(priv, exclude)
                if filtered_priv:
                    hasher.update(b"PRIV:")
                    _feed_dict(hasher, filtered_priv, seen)
            else:
                hasher.update(b"PRIV:")
                _feed_canonical(hasher, priv, seen)
        raw_dict = val.__dict__
        if len(raw_dict) != len(model_fields) or not (raw_dict.keys() <= model_fields.keys()):
            attrs = {
                k: v
                for k, v in raw_dict.items()
                if k not in model_fields and (exclude is None or k not in exclude)
            }
            if attrs:
                hasher.update(b"ATTR:")
                _feed_dict(hasher, attrs, seen)
        comp = cls.model_computed_fields
        if comp:
            cnames = sorted(k for k in comp if exclude is None or k not in exclude)
            if cnames:
                hasher.update(b"COMP:")
                hasher.update(str(len(cnames)).encode("ascii"))
                hasher.update(b":")
                for cname in cnames:
                    _feed_str(hasher, cname, tag=b"K")
                    try:
                        cval = getattr(val, cname)
                    except Exception as exc:
                        _feed_str(
                            hasher,
                            f"{type(exc).__module__}.{type(exc).__qualname__}:{exc}",
                            tag=b"CERR:",
                        )
                    else:
                        _feed_canonical(hasher, cval, seen)
                hasher.update(b";")
        hasher.update(b";")
    finally:
        seen.pop(oid, None)


def _feed_canonical(
    hasher: Any,
    val: Any,
    seen: dict[int, int],
    *,
    exclude: frozenset[str] | None = None,
) -> None:
    if val is None:
        hasher.update(b"N;")
        return
    if val is _MISSING:
        hasher.update(b"!;")
        return
    vtype = type(val)
    if vtype is bool:
        hasher.update(b"T;" if val else b"f;")
        return
    if isinstance(val, Enum):
        cls = type(val)
        _feed_str(hasher, f"{cls.__module__}.{cls.__qualname__}", tag=b"E")
        _feed_canonical(hasher, val.value, seen)
        return
    if vtype is int:
        _feed_bytes(hasher, b"I", hex(val).encode("ascii"))
        return
    if vtype is float:
        if math.isnan(val):
            hasher.update(b"F:nan:")
            hasher.update(struct.pack("!d", val))
            hasher.update(b";")
        elif math.isinf(val):
            hasher.update(b"F:+inf;" if val > 0.0 else b"F:-inf;")
        else:
            hasher.update(b"F:")
            hasher.update(struct.pack("!d", val))
            hasher.update(b";")
        return
    if vtype is str:
        _feed_str(hasher, val)
        return
    if vtype is list or vtype is tuple:
        oid = id(val)
        if oid in seen:
            _feed_cycle_ref(hasher, seen[oid])
            return
        seen[oid] = len(seen)
        try:
            hasher.update(b"L" if vtype is list else b"U")
            hasher.update(str(len(val)).encode("ascii"))
            hasher.update(b":")
            for item in val:
                _feed_canonical(hasher, item, seen)
            hasher.update(b";")
        finally:
            seen.pop(oid, None)
        return
    if vtype is dict:
        _feed_dict(hasher, val, seen)
        return
    if isinstance(val, BaseModel):
        _feed_model(hasher, val, seen, exclude=exclude)
        return
    if vtype is bytes:
        _feed_bytes(hasher, b"B", val)
        return
    if vtype is bytearray:
        _feed_bytes(hasher, b"Y", bytes(val))
        return
    if vtype is memoryview:
        _feed_bytes(hasher, b"V", val.tobytes())
        return
    if vtype in (set, frozenset):
        oid = id(val)
        if oid in seen:
            _feed_cycle_ref(hasher, seen[oid])
            return
        seen[oid] = len(seen)
        try:
            tag = b"Z" if vtype is set else b"z"
            digests = sorted(_canonical_digest_bytes(item, seen) for item in val)
            hasher.update(tag)
            hasher.update(str(len(digests)).encode("ascii"))
            hasher.update(b":")
            for dg in digests:
                hasher.update(dg)
            hasher.update(b";")
        finally:
            seen.pop(oid, None)
        return
    if isinstance(val, PurePath):
        _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}", tag=b"P")
        _feed_str(hasher, PurePath.__str__(val))
        return
    if isinstance(val, int):
        _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}", tag=b"IS:")
        _feed_bytes(hasher, b"I", hex(int.__index__(val)).encode("ascii"))
        return
    if isinstance(val, float):
        _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}", tag=b"FS:")
        _feed_bytes(hasher, b"F", struct.pack("!d", float.__float__(val)))
        return
    if isinstance(val, str):
        _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}", tag=b"SS:")
        _feed_str(hasher, str.__str__(val))
        return
    if isinstance(val, Mapping):
        _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}", tag=b"G")
        _feed_dict(hasher, val, seen)
        return
    _feed_str(hasher, f"{vtype.__module__}.{vtype.__qualname__}:{val!r}", tag=b"R")


def canonical_sha256(obj: Any, *, exclude: frozenset[str] | None = None) -> str:
    """Compute a deterministic SHA-256 hex digest immune to surrogates, NaN/Inf, and dict order."""
    hasher = hashlib.sha256()
    _feed_canonical(hasher, obj, {}, exclude=exclude)
    return hasher.hexdigest()


def compute_file_sha256(path: Path) -> str:
    """Stream-compute the SHA-256 hex digest of a file on disk."""
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def canonical_layer_mapping_key(mapping: DxfLayerMapping | None) -> tuple[tuple[str, ...], ...]:
    """Canonicalize DxfLayerMapping (None == empty model; retains '' since [''] is truthy)."""
    if mapping is None:
        return ((),) * len(_LAYER_MAPPING_ROLES)
    return tuple(
        tuple(sorted({item.strip().casefold() for item in getattr(mapping, role)}))
        for role in _LAYER_MAPPING_ROLES
    )


def building_solve_fingerprint(building: BuildingModel) -> str:
    """Hash canonical BuildingModel geometry/loads excluding ephemeral paths & underlay lines."""
    return canonical_sha256(building, exclude=_BUILDING_EPHEMERAL_FIELDS)


_STD_FAST_SCALARS: frozenset[type[object]] = frozenset({str, int, float, bool, type(None)})
_STD_EMPTY_TYPES: frozenset[type[object]] = frozenset()
_EXACT_STANDARDS_MODELS: frozenset[type[BaseModel]] = frozenset(
    obj
    for obj in vars(_standards_loader).values()
    if isinstance(obj, type) and issubclass(obj, BaseModel) and obj is not BaseModel
)
_EXACT_STANDARDS_ENUMS: frozenset[type[Enum]] = frozenset(
    obj
    for obj in vars(_standards_loader).values()
    if isinstance(obj, type) and issubclass(obj, Enum) and obj is not Enum
)
_STD_MODEL_FIELD_KEYS = {cls: cls.model_fields.keys() for cls in _EXACT_STANDARDS_MODELS}
_STD_SCALAR_MODELS: frozenset[type[BaseModel]] = frozenset(
    cls
    for cls in _EXACT_STANDARDS_MODELS
    if all(
        finfo.annotation in _STD_FAST_SCALARS
        or (
            get_origin(finfo.annotation) is types.UnionType
            and _STD_FAST_SCALARS.issuperset(get_args(finfo.annotation))
        )
        for finfo in cls.model_fields.values()
    )
)

type _StdFieldRule = tuple[
    str, int, frozenset[type[object]], frozenset[type[object]], type[BaseModel]
]


def _std_atom_types(ann: object) -> frozenset[type[object]] | None:
    """Return exact allowed Python types for a scalar, Enum, Literal, or scalar-Union slot."""
    if isinstance(ann, type) and (ann in _STD_FAST_SCALARS or ann in _EXACT_STANDARDS_ENUMS):
        return frozenset({ann})
    origin = get_origin(ann)
    args = get_args(ann)
    if origin is Literal and args and _STD_FAST_SCALARS.issuperset(map(type, args)):
        return frozenset(map(type, args))
    if (
        origin is types.UnionType
        and args
        and all(
            isinstance(a, type) and (a in _STD_FAST_SCALARS or a in _EXACT_STANDARDS_ENUMS)
            for a in args
        )
    ):
        return frozenset(args)
    return None


def _classify_standards_field(fname: str, ann: object) -> _StdFieldRule:
    """Build exact per-slot rule (kind 0..7, or -1 fallback) derived from field annotations."""
    if isinstance(ann, type) and ann in _EXACT_STANDARDS_MODELS:
        return (fname, 4, _STD_EMPTY_TYPES, _STD_EMPTY_TYPES, ann)
    atoms = _std_atom_types(ann)
    if atoms is not None:
        return (fname, 0, atoms, _STD_EMPTY_TYPES, BaseModel)
    origin = get_origin(ann)
    args = get_args(ann)
    if origin is list and len(args) == 1:
        elem = args[0]
        if isinstance(elem, type) and elem in _EXACT_STANDARDS_MODELS:
            return (fname, 5, _STD_EMPTY_TYPES, _STD_EMPTY_TYPES, elem)
        elem_atoms = _std_atom_types(elem)
        if elem_atoms is not None:
            return (fname, 1, elem_atoms, _STD_EMPTY_TYPES, BaseModel)
    if origin is dict and len(args) == 2:
        k_atoms = _std_atom_types(args[0])
        if k_atoms is not None and type(None) not in k_atoms:
            v_ann = args[1]
            if isinstance(v_ann, type) and v_ann in _EXACT_STANDARDS_MODELS:
                return (fname, 6, k_atoms, _STD_EMPTY_TYPES, v_ann)
            v_atoms = _std_atom_types(v_ann)
            if v_atoms is not None:
                return (fname, 2, k_atoms, v_atoms, BaseModel)
            if get_origin(v_ann) is dict and len(v_args := get_args(v_ann)) == 2:
                ik_atoms = _std_atom_types(v_args[0])
                if ik_atoms is not None and type(None) not in ik_atoms:
                    if isinstance(v_args[1], type) and v_args[1] in _EXACT_STANDARDS_MODELS:
                        return (fname, 7, k_atoms, ik_atoms, v_args[1])
                    if _std_atom_types(v_args[1]) is not None:
                        return (fname, 3, k_atoms, ik_atoms, BaseModel)
    return (fname, -1, _STD_EMPTY_TYPES, _STD_EMPTY_TYPES, BaseModel)


_STD_MODEL_RULES: dict[type[BaseModel], tuple[_StdFieldRule, ...]] = {
    cls: tuple(
        _classify_standards_field(fname, finfo.annotation)
        for fname, finfo in cls.model_fields.items()
    )
    for cls in _EXACT_STANDARDS_MODELS
    if cls not in _STD_SCALAR_MODELS
}


def _is_exact_standards_tree(
    val: object,
    _depth: int = 0,
    *,
    expected_model: type[BaseModel] = StandardsBundle,
) -> bool:
    """Return True iff *val* matches exact per-slot StandardsBundle model/enum/container types."""
    if (
        _depth > 16
        or type(val) is not expected_model
        or expected_model not in _EXACT_STANDARDS_MODELS
        or not isinstance(val, BaseModel)
    ):
        return False
    data = val.__dict__
    if (
        val.__pydantic_extra__
        or val.__pydantic_private__
        or data.keys() != _STD_MODEL_FIELD_KEYS[expected_model]
    ):
        return False
    if expected_model in _STD_SCALAR_MODELS:
        return _STD_FAST_SCALARS.issuperset(map(type, data.values()))
    next_depth = _depth + 1
    for fname, kind, outer_t, inner_t, sub_cls in _STD_MODEL_RULES[expected_model]:
        fv = data[fname]
        if kind == 0:
            if type(fv) not in outer_t:
                return False
        elif kind == 4:
            if not _is_exact_standards_tree(fv, next_depth, expected_model=sub_cls):
                return False
        elif kind == 2:
            if (
                type(fv) is not dict
                or not outer_t.issuperset(map(type, fv))
                or not inner_t.issuperset(map(type, fv.values()))
            ):
                return False
        elif kind == 1:
            if type(fv) is not list or not outer_t.issuperset(map(type, fv)):
                return False
        elif kind == 5:
            if type(fv) is not list:
                return False
            for item in fv:
                if not _is_exact_standards_tree(item, next_depth, expected_model=sub_cls):
                    return False
        elif kind == 6:
            if type(fv) is not dict or not outer_t.issuperset(map(type, fv)):
                return False
            for mv in fv.values():
                if not _is_exact_standards_tree(mv, next_depth, expected_model=sub_cls):
                    return False
        elif kind == 3:
            if type(fv) is not dict or not outer_t.issuperset(map(type, fv)):
                return False
            for iv in fv.values():
                if (
                    type(iv) is not dict
                    or not inner_t.issuperset(map(type, iv))
                    or not _STD_FAST_SCALARS.issuperset(map(type, iv.values()))
                ):
                    return False
        elif kind == 7:
            if type(fv) is not dict or not outer_t.issuperset(map(type, fv)):
                return False
            inner_depth = next_depth + 1
            for iv in fv.values():
                if type(iv) is not dict or not inner_t.issuperset(map(type, iv)):
                    return False
                for mv in iv.values():
                    if not _is_exact_standards_tree(mv, inner_depth, expected_model=sub_cls):
                        return False
        else:
            return False
    return True


def standards_fingerprint(standards: StandardsBundle, standards_dir: Path | None) -> str:
    """Compute live content fingerprint for StandardsBundle + resolved standards directory.

    Serializes directly via Rust-backed ``pydantic_core`` on every call so in-place mutations
    to mutable ``StandardsBundle`` objects immediately produce a fresh digest without stale
    identity caches or weakref GC-callback locks.
    """
    resolved = str(resolve_standards_dir(standards_dir).resolve())
    bundle_fp: str | None = None
    if type(standards) is StandardsBundle and _is_exact_standards_tree(standards):
        raw: bytes | None
        try:
            raw = pydantic_core.to_json(
                standards.model_dump(warnings="error"),
                inf_nan_mode="constants",
            )
        except (TypeError, ValueError):
            raw = None
        if raw is not None and b"NaN" not in raw and b'"nan":' not in raw:
            bundle_fp = "J:" + hashlib.sha256(raw).hexdigest()
    if bundle_fp is None:
        bundle_fp = "C:" + canonical_sha256(standards)
    return canonical_sha256((resolved, bundle_fp))


def vendor_selectivity_fingerprint() -> str:
    """Hash vendor_selectivity.yaml directly on every call (~0.3 ms, immune to mtime reuse)."""
    default_root = resolve_standards_dir(None).resolve()
    yaml_path = default_root / "vendor_selectivity.yaml"
    key = str(yaml_path)
    try:
        file_digest = compute_file_sha256(yaml_path)
    except FileNotFoundError:
        return canonical_sha256((key, "missing"))
    except OSError:
        return canonical_sha256((key, "unreadable"))
    return canonical_sha256((key, file_digest))


# ---------------------------------------------------------------------------
# Dirty-stage override slicing & fail-safe unknown-field routing to S1
# ---------------------------------------------------------------------------


def _unknown_override_fields(
    cls: type[DesignOverrides] = DesignOverrides,
) -> tuple[str, ...]:
    return tuple(sorted(set(cls.model_fields.keys()) - ALL_KNOWN_OVERRIDE_FIELDS))


def _unknown_eac_metadata_fields(
    cls: type[EacProjectMetadata] = EacProjectMetadata,
) -> tuple[str, ...]:
    return tuple(sorted(set(cls.model_fields.keys()) - ALL_KNOWN_EAC_METADATA_FIELDS))


def _board_id_submap(overrides: DesignOverrides) -> tuple[tuple[str, str], ...]:
    # Keep entries with non-None whitespace (stripped to "") because tree_overrides.py checks
    # `ov.board_id is not None` before entering the reassignment branch.
    pairs = [
        (cid, ov.board_id.strip())
        for cid, ov in overrides.circuit_overrides.items()
        if ov.board_id is not None
    ]
    pairs.sort(key=lambda item: item[0].encode("utf-8", errors="surrogatepass"))
    return tuple(pairs)


def _s1_override_slice(overrides: DesignOverrides) -> dict[str, Any]:
    out: dict[str, Any] = {f: getattr(overrides, f) for f in sorted(S1_OVERRIDE_FIELDS)}
    unknown_ov = _unknown_override_fields(type(overrides))
    if unknown_ov:
        out["__unknown_overrides__"] = {
            f: getattr(overrides, f, _MISSING) for f in unknown_ov
        }
    if overrides.model_extra:
        out["__extra_overrides__"] = overrides.model_extra
    meta = overrides.eac_metadata
    if meta is not None:
        unknown_meta = _unknown_eac_metadata_fields(type(meta))
        if unknown_meta:
            out["__unknown_eac_metadata__"] = {
                f: getattr(meta, f, _MISSING) for f in unknown_meta
            }
        if meta.model_extra:
            out["__extra_eac_metadata__"] = meta.model_extra
    elif _unknown_eac_metadata_fields(EacProjectMetadata):
        out["__unknown_eac_metadata__"] = None
    return out


def _s2_override_slice(overrides: DesignOverrides) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in sorted(S2_OVERRIDE_FIELDS):
        val = getattr(overrides, f)
        if f == "residential_brief" and val is None:
            val = _DEFAULT_BRIEF
        out[f] = val
    return out


def _s3_override_slice(overrides: DesignOverrides) -> dict[str, Any]:
    out: dict[str, Any] = {f: getattr(overrides, f) for f in sorted(S3_OVERRIDE_FIELDS)}
    out["__circuit_board_ids__"] = _board_id_submap(overrides)
    return out


def _s4_override_slice(overrides: DesignOverrides) -> dict[str, Any]:
    out: dict[str, Any] = {f: getattr(overrides, f) for f in sorted(S4_OVERRIDE_FIELDS)}
    meta = overrides.eac_metadata
    out["__supply_connection_type__"] = (
        meta.supply_connection_type if meta is not None else "underground"
    )
    return out


def _s5_override_slice(overrides: DesignOverrides) -> dict[str, Any]:
    rates = overrides.boq_rate_overrides
    return {
        "boq_rate_overrides": rates if rates is not None else _DEFAULT_BOQ_RATES,
        "boq_pricing_mode": overrides.boq_pricing_mode,
        "tender_boq_blank_rates": overrides.tender_boq_blank_rates,
    }


def _s6_override_slice(overrides: DesignOverrides | None) -> dict[str, Any]:
    eff = overrides if overrides is not None else _DEFAULT_OVERRIDES
    meta = eff.eac_metadata
    meta_s6 = (
        {f: getattr(meta, f) for f in sorted(S6_EAC_METADATA_FIELDS)}
        if meta is not None
        else None
    )
    out: dict[str, Any] = {f: getattr(eff, f) for f in sorted(S6_OVERRIDE_FIELDS)}
    out["__overrides_present__"] = overrides is not None
    out["__eac_metadata_s6__"] = meta_s6
    return out


def classify_dirty_stage(
    prev: DesignOverrides | None,
    curr: DesignOverrides | None,
) -> str:
    """Return the earliest pipeline stage invalidated when transitioning ``prev -> curr``.

    Returns one of ``"S1"``, ``"S2"``, ``"S3"``, ``"S4"``, ``"S5"``, ``"S6"``, or ``"NONE"``.
    Any unknown/unclassified field on ``DesignOverrides`` or ``EacProjectMetadata`` fails safe
    to ``"S1"``.
    """
    eff_prev = prev if prev is not None else _DEFAULT_OVERRIDES
    eff_curr = curr if curr is not None else _DEFAULT_OVERRIDES
    stage_extractors: tuple[tuple[str, Callable[[DesignOverrides], dict[str, Any]]], ...] = (
        ("S1", _s1_override_slice),
        ("S2", _s2_override_slice),
        ("S3", _s3_override_slice),
        ("S4", _s4_override_slice),
        ("S5", _s5_override_slice),
    )
    for stage_name, extractor in stage_extractors:
        if canonical_sha256(extractor(eff_prev)) != canonical_sha256(extractor(eff_curr)):
            return stage_name
    if canonical_sha256(_s6_override_slice(prev)) != canonical_sha256(_s6_override_slice(curr)):
        return "S6"
    return "NONE"


@dataclass(frozen=True)
class StageKeyBundle:
    """Chained SHA-256 stage keys for S0..S5 lookups."""

    s0_key: str
    s1_key: str
    s2_key: str
    s2_graph_key: str
    s3_base_key: str
    s4_key: str
    s5_key: str
    circuit_override_keys: frozenset[str]


def build_stage_keys(
    building: BuildingModel,
    overrides: DesignOverrides | None,
    standards: StandardsBundle,
    standards_dir: Path | None,
) -> StageKeyBundle:
    """Compute chained deterministic SHA-256 keys for S0..S5 checkpoints."""
    eff = overrides if overrides is not None else _DEFAULT_OVERRIDES
    std_fp = standards_fingerprint(standards, standards_dir)
    bldg_fp = building_solve_fingerprint(building)
    s0_key = canonical_sha256(("s0", bldg_fp, std_fp))
    s1_key = canonical_sha256(("s1", s0_key, _s1_override_slice(eff)))
    s2_key = canonical_sha256(("s2", s1_key, _s2_override_slice(eff)))
    s2_graph_key = canonical_sha256(
        (
            "s2g",
            s2_key,
            eff.deleted_device_ids,
            eff.moved_devices_mm,
            eff.custom_devices,
        )
    )
    s3_base_key = canonical_sha256(("s3", s2_key, _s3_override_slice(eff)))
    vsel_fp = vendor_selectivity_fingerprint()
    s4_key = canonical_sha256(("s4", s3_base_key, _s4_override_slice(eff), vsel_fp))
    s5_key = canonical_sha256(("s5", s4_key, _s5_override_slice(eff)))
    return StageKeyBundle(
        s0_key=s0_key,
        s1_key=s1_key,
        s2_key=s2_key,
        s2_graph_key=s2_graph_key,
        s3_base_key=s3_base_key,
        s4_key=s4_key,
        s5_key=s5_key,
        circuit_override_keys=frozenset(eff.circuit_overrides.keys()),
    )


# ---------------------------------------------------------------------------
# Checkpoint dataclasses (frozen shells holding private cloned snapshots)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class S0FileCheckpoint:
    building: BuildingModel
    flags: tuple[ReviewFlag, ...]


@dataclass(frozen=True)
class S1Checkpoint:
    building_s1: BuildingModel
    room_type_flags: tuple[ReviewFlag, ...]
    wet_zones: tuple[RoomWetZones, ...]
    wet_zone_flags: tuple[ReviewFlag, ...]


@dataclass(frozen=True)
class S2Checkpoint:
    building_s2: BuildingModel
    wet_zones: tuple[RoomWetZones, ...]
    placed_devices: tuple[PlacedDevice, ...]
    s2_flags: tuple[ReviewFlag, ...]


@dataclass(frozen=True)
class S3Checkpoint:
    building_s3: BuildingModel
    wet_zones: tuple[RoomWetZones, ...]
    specs_s3: tuple[CircuitSpec, ...]
    bound_devices: tuple[PlacedDevice, ...]
    switch_legs: tuple[SwitchLeg, ...]
    routed_circuits: tuple[RoutedCircuit, ...]
    routed_lengths_m: dict[str, float]
    lumen_checks: tuple[RoomLumenCheck, ...]
    s3_flags: tuple[ReviewFlag, ...]
    rot_flag_index: int
    split_candidates: frozenset[str]
    protected_mask: frozenset[str]


@dataclass(frozen=True)
class S4Checkpoint:
    design_s4: ElectricalDesignResult
    wet_zones: tuple[RoomWetZones, ...]
    bound_devices: tuple[PlacedDevice, ...]
    switch_legs: tuple[SwitchLeg, ...]
    routed_circuits: tuple[RoutedCircuit, ...]
    s4_flags: tuple[ReviewFlag, ...]
    total_conduit_m: float
    rot_flag_index: int


@dataclass(frozen=True)
class S5Checkpoint:
    design_s5: ElectricalDesignResult
    spatial_s5: SpatialLayoutResult
    rot_flag_index: int
    raw_device_ids: tuple[str, ...] | None = None


# ---------------------------------------------------------------------------
# Thread-safe bounded LRU primitives
# ---------------------------------------------------------------------------


class BoundedLRU[K, V]:
    """Thread-safe bounded OrderedDict LRU cache with hit/miss/eviction metrics."""

    def __init__(self, max_entries: int) -> None:
        self._max_entries = max(0, max_entries)
        self._lock = threading.Lock()
        self._data: OrderedDict[K, V] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    @property
    def max_entries(self) -> int:
        return self._max_entries

    def get(self, key: K) -> V | None:
        with self._lock:
            val = self._data.get(key)
            if val is None:
                self._misses += 1
                return None
            self._data.move_to_end(key)
            self._hits += 1
            return val

    def put(self, key: K, value: V) -> None:
        if self._max_entries <= 0:
            return
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = value
            while len(self._data) > self._max_entries:
                self._data.popitem(last=False)
                self._evictions += 1

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": len(self._data),
                "evictions": self._evictions,
                "max_entries": self._max_entries,
            }


class S3VariantLRU:
    """Thread-safe bounded LRU for S3 checkpoints indexed by split-protection mask."""

    def __init__(
        self,
        max_entries: int = DEFAULT_STAGE_CACHE_MAX_ENTRIES,
        max_variants_per_key: int = DEFAULT_S3_MAX_VARIANTS_PER_KEY,
    ) -> None:
        self._max_entries = max(0, max_entries)
        self._max_variants_per_key = max(1, max_variants_per_key)
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, list[S3Checkpoint]] = OrderedDict()
        self._total_entries = 0
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(self, base_key: str, circuit_override_keys: frozenset[str]) -> S3Checkpoint | None:
        with self._lock:
            variants = self._buckets.get(base_key)
            if not variants:
                self._misses += 1
                return None
            for idx, ckpt in enumerate(variants):
                if (circuit_override_keys & ckpt.split_candidates) == ckpt.protected_mask:
                    if idx != len(variants) - 1:
                        variants.append(variants.pop(idx))
                    self._buckets.move_to_end(base_key)
                    self._hits += 1
                    return ckpt
            self._misses += 1
            return None

    def put(self, base_key: str, ckpt: S3Checkpoint) -> None:
        if self._max_entries <= 0:
            return
        sig = (ckpt.split_candidates, ckpt.protected_mask)
        with self._lock:
            variants = self._buckets.get(base_key)
            if variants is None:
                variants = []
                self._buckets[base_key] = variants
            else:
                self._buckets.move_to_end(base_key)
                for idx, existing in enumerate(variants):
                    if (existing.split_candidates, existing.protected_mask) == sig:
                        variants.pop(idx)
                        self._total_entries -= 1
                        break
            variants.append(ckpt)
            self._total_entries += 1
            while len(variants) > self._max_variants_per_key:
                variants.pop(0)
                self._total_entries -= 1
                self._evictions += 1
            while self._total_entries > self._max_entries and self._buckets:
                oldest_key, oldest_variants = next(iter(self._buckets.items()))
                oldest_variants.pop(0)
                self._total_entries -= 1
                self._evictions += 1
                if not oldest_variants:
                    del self._buckets[oldest_key]

    def clear(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._total_entries = 0
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": self._total_entries,
                "evictions": self._evictions,
                "max_entries": self._max_entries,
            }


class ConduitGraphCachePool:
    """Exclusive checkout/checkin LRU pool preventing concurrent ConduitGraphCache mutation."""

    def __init__(self, max_entries: int = DEFAULT_GRAPH_POOL_MAX_ENTRIES) -> None:
        self._max_entries = max(0, max_entries)
        self._lock = threading.Lock()
        self._pool: OrderedDict[str, ConduitGraphCache] = OrderedDict()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def checkout(self, key: str) -> ConduitGraphCache | None:
        with self._lock:
            cache = self._pool.pop(key, None)
            if cache is None:
                self._misses += 1
                return None
            self._hits += 1
            return cache

    def checkin(self, key: str, cache: ConduitGraphCache) -> None:
        if self._max_entries <= 0:
            return
        with self._lock:
            if key in self._pool:
                self._pool.move_to_end(key)
            self._pool[key] = cache
            while len(self._pool) > self._max_entries:
                self._pool.popitem(last=False)
                self._evictions += 1

    def clear(self) -> None:
        with self._lock:
            self._pool.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "hits": self._hits,
                "misses": self._misses,
                "entries": len(self._pool),
                "evictions": self._evictions,
                "max_entries": self._max_entries,
            }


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
        if remove_dir and self._owns_dir and self._cache_dir.exists() and not os.path.islink(
            self._cache_dir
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


S0_FILE_CACHE: BoundedLRU[str, S0FileCheckpoint] = BoundedLRU(DEFAULT_S0_FILE_MAX_ENTRIES)
S0_MULTIFLOOR_CACHE: BoundedLRU[str, tuple[BuildingModel, tuple[ReviewFlag, ...]]] = BoundedLRU(
    DEFAULT_S0_MULTIFLOOR_MAX_ENTRIES
)
S1_CACHE: BoundedLRU[str, S1Checkpoint] = BoundedLRU(DEFAULT_STAGE_CACHE_MAX_ENTRIES)
S2_CACHE: BoundedLRU[str, S2Checkpoint] = BoundedLRU(DEFAULT_STAGE_CACHE_MAX_ENTRIES)
S2_GRAPH_POOL = ConduitGraphCachePool(DEFAULT_GRAPH_POOL_MAX_ENTRIES)
S3_CACHE = S3VariantLRU(DEFAULT_STAGE_CACHE_MAX_ENTRIES, DEFAULT_S3_MAX_VARIANTS_PER_KEY)
S4_CACHE: BoundedLRU[str, S4Checkpoint] = BoundedLRU(DEFAULT_STAGE_CACHE_MAX_ENTRIES)
S5_CACHE: BoundedLRU[str, S5Checkpoint] = BoundedLRU(DEFAULT_STAGE_CACHE_MAX_ENTRIES)

@dataclass
class _S6Counter:
    hits: int = 0


_S6_STATS_LOCK = threading.Lock()
_S6_COUNTER = _S6Counter()


def record_s6_hit() -> None:
    """Increment the S6 replay hit counter."""
    with _S6_STATS_LOCK:
        _S6_COUNTER.hits += 1


def get_or_ingest_multifloor_dxf(
    floor_files: list[tuple[str, Path]],
    *,
    ingest_fn: Callable[..., tuple[BuildingModel, list[ReviewFlag]]],
    orig_ingest_fn: Callable[..., tuple[BuildingModel, list[ReviewFlag]]],
    submain_lengths_m: dict[str, float] | None = None,
    building_type: BuildingType | None = None,
    pv_capacity_kva: float = 0.0,
    layer_mapping: DxfLayerMapping | None = None,
    project_name: str | None = None,
    floor_gap_mm: float = 3000.0,
    use_cache: bool = True,
) -> tuple[BuildingModel, list[ReviewFlag]]:
    """Bounded SHA-256 LRU wrapper for ``ingest_multi_floor_dxf`` restoring live temp paths."""
    call_kwargs: dict[str, Any] = {
        "submain_lengths_m": submain_lengths_m,
        "building_type": building_type,
        "pv_capacity_kva": pv_capacity_kva,
        "layer_mapping": layer_mapping,
    }
    if project_name is not None:
        call_kwargs["project_name"] = project_name
    if floor_gap_mm != 3000.0:
        call_kwargs["floor_gap_mm"] = floor_gap_mm

    if not use_cache or ingest_fn is not orig_ingest_fn or not floor_files:
        return ingest_fn(floor_files, **call_kwargs)

    floor_sigs: list[tuple[str, str, str]] = []
    for idx, (label, path) in enumerate(floor_files):
        if not path.is_file():
            return ingest_fn(floor_files, **call_kwargs)
        try:
            digest = compute_file_sha256(path)
        except OSError:
            return ingest_fn(floor_files, **call_kwargs)
        norm_label = label.strip().upper() or f"F{idx}"
        floor_sigs.append((norm_label, digest, path.name))

    std = load_standards(None)
    cache_key = canonical_sha256(
        (
            "s0_mf",
            tuple(floor_sigs),
            submain_lengths_m,
            standards_fingerprint(std, None),
            building_type.value if building_type is not None else None,
            canonical_layer_mapping_key(layer_mapping),
            pv_capacity_kva,
            project_name,
            floor_gap_mm,
        )
    )
    cached = S0_MULTIFLOOR_CACHE.get(cache_key)
    if cached is not None:
        cached_model, cached_flags = cached
        restored = deep_clone(cached_model)
        live_underlays = [
            ref.model_copy(update={"source_file": str(path)})
            for ref, (_, path) in zip(restored.floor_underlays, floor_files, strict=True)
        ]
        restored = restored.model_copy(
            update={
                "source_file": ",".join(str(path) for _, path in floor_files),
                "floor_underlays": live_underlays,
            }
        )
        return restored, [f.model_copy() for f in cached_flags]

    model, flags = ingest_fn(floor_files, **call_kwargs)
    S0_MULTIFLOOR_CACHE.put(
        cache_key,
        (deep_clone(model), tuple(f.model_copy() for f in flags)),
    )
    return model, flags


def clear_session_caches() -> None:
    """Clear all in-memory stage/ingest caches and remove cached DWG disk entries."""
    S0_FILE_CACHE.clear()
    S0_MULTIFLOOR_CACHE.clear()
    S1_CACHE.clear()
    S2_CACHE.clear()
    S2_GRAPH_POOL.clear()
    S3_CACHE.clear()
    S4_CACHE.clear()
    S5_CACHE.clear()
    with _S6_STATS_LOCK:
        _S6_COUNTER.hits = 0
    with _GLOBAL_DWG_LOCK:
        dwg_caches = list(_GLOBAL_DWG_CACHES.values())
    for cache in dwg_caches:
        cache.clear(remove_dir=False)


def get_session_cache_stats() -> dict[str, dict[str, int]]:
    """Return a snapshot of hit/miss/entry/eviction counters for every session cache."""
    env_raw = os.environ.get("CYELEC_DWG_CACHE_DIR", "").strip()
    env_key = env_raw or None
    with _GLOBAL_DWG_LOCK:
        if _GLOBAL_DWG_STATE.cache is not None and env_key == _GLOBAL_DWG_STATE.env_key:
            dwg_cache: DwgDiskCache | None = _GLOBAL_DWG_STATE.cache
        else:
            raw_dir = Path(env_key) if env_key is not None else _default_owned_dwg_dir()
            dwg_cache = _GLOBAL_DWG_CACHES.get(Path(os.path.abspath(raw_dir)))
    dwg_stats = (
        dwg_cache.stats()
        if dwg_cache is not None
        else {
            "hits": 0,
            "misses": 0,
            "entries": 0,
            "evictions": 0,
            "total_bytes": 0,
            "max_entries": DEFAULT_DWG_CACHE_MAX_ENTRIES,
            "max_bytes": DEFAULT_DWG_CACHE_MAX_BYTES,
        }
    )
    with _S6_STATS_LOCK:
        s6_hits = _S6_COUNTER.hits
    return {
        "dwg_disk": dwg_stats,
        "s0_file": S0_FILE_CACHE.stats(),
        "s0_multifloor": S0_MULTIFLOOR_CACHE.stats(),
        "s1": S1_CACHE.stats(),
        "s2": S2_CACHE.stats(),
        "s2_graph": S2_GRAPH_POOL.stats(),
        "s3": S3_CACHE.stats(),
        "s4": S4_CACHE.stats(),
        "s5": S5_CACHE.stats(),
        "s6_hits": {"hits": s6_hits},
    }


__all__ = [
    "ALL_KNOWN_EAC_METADATA_FIELDS",
    "ALL_KNOWN_OVERRIDE_FIELDS",
    "BoundedLRU",
    "ConduitGraphCachePool",
    "DEFAULT_DWG_CACHE_MAX_BYTES",
    "DEFAULT_DWG_CACHE_MAX_ENTRIES",
    "DwgDiskCache",
    "S0FileCheckpoint",
    "S0_FILE_CACHE",
    "S0_MULTIFLOOR_CACHE",
    "S1Checkpoint",
    "S1_CACHE",
    "S1_OVERRIDE_FIELDS",
    "S2Checkpoint",
    "S2_CACHE",
    "S2_GRAPH_POOL",
    "S2_OVERRIDE_FIELDS",
    "S3Checkpoint",
    "S3VariantLRU",
    "S3_CACHE",
    "S3_OVERRIDE_FIELDS",
    "S4Checkpoint",
    "S4_CACHE",
    "S4_EAC_METADATA_FIELDS",
    "S4_OVERRIDE_FIELDS",
    "S5Checkpoint",
    "S5_CACHE",
    "S5_OVERRIDE_FIELDS",
    "S6_EAC_METADATA_FIELDS",
    "S6_OVERRIDE_FIELDS",
    "SPLIT_OVERRIDE_FIELDS",
    "StageKeyBundle",
    "build_stage_keys",
    "building_solve_fingerprint",
    "canonical_layer_mapping_key",
    "canonical_sha256",
    "classify_dirty_stage",
    "clear_session_caches",
    "compute_file_sha256",
    "deep_clone",
    "get_or_convert_dwg_to_dxf",
    "get_or_ingest_multifloor_dxf",
    "get_session_cache_stats",
    "is_dwg_bridge_patched",
    "record_s6_hit",
    "resolve_dwg_converter_key",
    "standards_fingerprint",
    "vendor_selectivity_fingerprint",
]
