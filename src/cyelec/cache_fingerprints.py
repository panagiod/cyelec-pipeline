"""Deterministic canonical SHA-256 fingerprinting, deep-clone, and S0-S6 stage keys.

Import DAG invariant: leaf cache module sitting strictly below ``cyelec.dwg_disk_cache``,
``cyelec.session_cache``, ``cyelec.pipeline``, ``cyelec.api.*``, and ``cyelec.cli``.
"""

from __future__ import annotations

import copy
import hashlib
import math
import struct
import types
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path, PurePath
from typing import Any, Literal, cast, get_args, get_origin

import pydantic_core
from pydantic import BaseModel

from cyelec import standards_loader as _standards_loader
from cyelec.models.building import (
    BuildingModel,
    DxfLayerMapping,
    Point2D,
)
from cyelec.models.electrical import (
    BoqRateOverrides,
    DesignOverrides,
    EacProjectMetadata,
    ResidentialSystemsBrief,
)
from cyelec.standards_loader import StandardsBundle, resolve_standards_dir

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
        out["__unknown_overrides__"] = {f: getattr(overrides, f, _MISSING) for f in unknown_ov}
    if overrides.model_extra:
        out["__extra_overrides__"] = overrides.model_extra
    meta = overrides.eac_metadata
    if meta is not None:
        unknown_meta = _unknown_eac_metadata_fields(type(meta))
        if unknown_meta:
            out["__unknown_eac_metadata__"] = {f: getattr(meta, f, _MISSING) for f in unknown_meta}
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
        {f: getattr(meta, f) for f in sorted(S6_EAC_METADATA_FIELDS)} if meta is not None else None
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
