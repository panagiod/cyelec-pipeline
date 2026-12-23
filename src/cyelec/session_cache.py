"""Bounded thread-safe SHA-256 ingest, DWG disk, and incremental S0-S6 session caches.

Import DAG invariant: this module sits strictly below ``cyelec.pipeline``, ``cyelec.api.*``,
and ``cyelec.cli`` — it never imports any of those modules (even lazily or under TYPE_CHECKING).
"""

from __future__ import annotations

import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cyelec.cache_fingerprints import (
    ALL_KNOWN_EAC_METADATA_FIELDS as ALL_KNOWN_EAC_METADATA_FIELDS,
)
from cyelec.cache_fingerprints import (
    ALL_KNOWN_OVERRIDE_FIELDS as ALL_KNOWN_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S1_OVERRIDE_FIELDS as S1_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S2_OVERRIDE_FIELDS as S2_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S3_OVERRIDE_FIELDS as S3_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S4_EAC_METADATA_FIELDS as S4_EAC_METADATA_FIELDS,
)
from cyelec.cache_fingerprints import (
    S4_OVERRIDE_FIELDS as S4_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S5_OVERRIDE_FIELDS as S5_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    S6_EAC_METADATA_FIELDS as S6_EAC_METADATA_FIELDS,
)
from cyelec.cache_fingerprints import (
    S6_OVERRIDE_FIELDS as S6_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    SPLIT_OVERRIDE_FIELDS as SPLIT_OVERRIDE_FIELDS,
)
from cyelec.cache_fingerprints import (
    StageKeyBundle as StageKeyBundle,
)
from cyelec.cache_fingerprints import (
    _is_exact_standards_tree as _is_exact_standards_tree,
)
from cyelec.cache_fingerprints import (
    build_stage_keys as build_stage_keys,
)
from cyelec.cache_fingerprints import (
    building_solve_fingerprint as building_solve_fingerprint,
)
from cyelec.cache_fingerprints import (
    canonical_layer_mapping_key as canonical_layer_mapping_key,
)
from cyelec.cache_fingerprints import (
    canonical_sha256 as canonical_sha256,
)
from cyelec.cache_fingerprints import (
    classify_dirty_stage as classify_dirty_stage,
)
from cyelec.cache_fingerprints import (
    compute_file_sha256 as compute_file_sha256,
)
from cyelec.cache_fingerprints import (
    deep_clone as deep_clone,
)
from cyelec.cache_fingerprints import (
    standards_fingerprint as standards_fingerprint,
)
from cyelec.cache_fingerprints import (
    vendor_selectivity_fingerprint as vendor_selectivity_fingerprint,
)
from cyelec.dwg_disk_cache import (
    _CONV_KEY_REFS as _CONV_KEY_REFS,
)
from cyelec.dwg_disk_cache import (
    _GLOBAL_DWG_CACHES,
    _GLOBAL_DWG_LOCK,
    _GLOBAL_DWG_STATE,
    _default_owned_dwg_dir,
)
from cyelec.dwg_disk_cache import (
    _OWNED_DWG_DIRS as _OWNED_DWG_DIRS,
)
from cyelec.dwg_disk_cache import (
    DEFAULT_DWG_CACHE_MAX_BYTES as DEFAULT_DWG_CACHE_MAX_BYTES,
)
from cyelec.dwg_disk_cache import (
    DEFAULT_DWG_CACHE_MAX_ENTRIES as DEFAULT_DWG_CACHE_MAX_ENTRIES,
)
from cyelec.dwg_disk_cache import (
    DwgDiskCache as DwgDiskCache,
)
from cyelec.dwg_disk_cache import (
    _default_converter_key as _default_converter_key,
)
from cyelec.dwg_disk_cache import (
    _extract_ver_suffix as _extract_ver_suffix,
)
from cyelec.dwg_disk_cache import (
    _get_global_dwg_cache as _get_global_dwg_cache,
)
from cyelec.dwg_disk_cache import (
    _rewrite_dwg_flag_name as _rewrite_dwg_flag_name,
)
from cyelec.dwg_disk_cache import (
    get_or_convert_dwg_to_dxf as get_or_convert_dwg_to_dxf,
)
from cyelec.dwg_disk_cache import (
    is_dwg_bridge_patched as is_dwg_bridge_patched,
)
from cyelec.dwg_disk_cache import (
    resolve_dwg_converter_key as resolve_dwg_converter_key,
)
from cyelec.models.building import (
    BuildingModel,
    BuildingType,
    DxfLayerMapping,
)
from cyelec.models.electrical import (
    CircuitSpec,
    ElectricalDesignResult,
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
from cyelec.standards_loader import load_standards

# ---------------------------------------------------------------------------
# Cache capacity defaults (bounded for 256 MiB /tmp tmpfs & 2 GiB Cloud Run)
# ---------------------------------------------------------------------------

DEFAULT_S0_FILE_MAX_ENTRIES = 16
DEFAULT_S0_MULTIFLOOR_MAX_ENTRIES = 12
DEFAULT_STAGE_CACHE_MAX_ENTRIES = 16
DEFAULT_GRAPH_POOL_MAX_ENTRIES = 8
DEFAULT_S3_MAX_VARIANTS_PER_KEY = 4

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
