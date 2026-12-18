"""Comprehensive unit tests for M3a (P2-A1, P2-A1b, P2-D2).

Covers:
- Bounded thread-safe atomic DWG disk LRU cache (`DwgDiskCache`, `get_or_convert_dwg_to_dxf`)
- Bounded SHA-256 `BuildingModel` S0 ingest cache & multi-floor ingest wrapper
- Canonical surrogate-, NaN/+-Inf-, -0.0-, & dict-order-safe fingerprinting
- Exhaustive 43/43 `DesignOverrides` & 22/22 `EacProjectMetadata` dirty-stage classification +
  unknown-field fail-safe to S1
- Cold (`use_cache=False`) vs incremental (`use_cache=True`) exact `model_dump()` parity across
  every stage transition S0..S6 (incl. auto-split `protected_ids`, `board_id`, `ambient_temp_c`,
  `db_location_override_mm`, `supply_connection_type`, BOQ modes, and full S6 rotation lifecycle)
- Deep mutation isolation (input & output), anti-spoofing of `source_sha256`, `extra_flags`
  isolation, LRU eviction, multi-threaded concurrency, and monkeypatch bypass safety
- `network_solver.py` exact O(1) 10 mm grid snap (all 5 counterexamples + negative coords +
  empty graph) and Neumaier-compensated O(N) ring Kirchhoff metrics
"""

from __future__ import annotations

import gc
import math
import os
import random
import shutil
import stat
import struct
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import MappingProxyType
from typing import Any

import networkx as nx
import pytest
from pydantic import ConfigDict, ValidationError

import cyelec.api.workers as api_workers
import cyelec.pipeline as pipeline_mod
import cyelec.session_cache as session_cache_mod
from cyelec.ingest import dwg_bridge, dxf_ingest
from cyelec.models.building import (
    BenchmarkTemplate,
    BuildingModel,
    BuildingType,
    DistributionBoardAnchor,
    DxfLayerMapping,
    FloorUnderlayRef,
    Point2D,
    Room,
    RoomType,
    WallSegment,
)
from cyelec.models.electrical import (
    BoqRateOverrides,
    CircuitCategory,
    CircuitOverride,
    CircuitSpec,
    CircuitTopology,
    CustomCircuitSpec,
    CustomDeviceSpec,
    CustomSubBoardSpec,
    DesignOverrides,
    EacProfile,
    EacProjectMetadata,
    EarthingSystem,
    ReportLanguage,
    ResidentialSystemsBrief,
    ReviewFlag,
    ReviewSeverity,
    TenantBranding,
)
from cyelec.models.spatial import (
    ConduitSegment,
    DeviceType,
    Phase2DesignResult,
    PlacedDevice,
    RoutedCircuit,
)
from cyelec.pipeline import export_phase3_deliverables, run_phase2_pipeline
from cyelec.session_cache import (
    ALL_KNOWN_EAC_METADATA_FIELDS,
    ALL_KNOWN_OVERRIDE_FIELDS,
    DEFAULT_DWG_CACHE_MAX_BYTES,
    S1_OVERRIDE_FIELDS,
    S2_OVERRIDE_FIELDS,
    S3_OVERRIDE_FIELDS,
    S4_EAC_METADATA_FIELDS,
    S4_OVERRIDE_FIELDS,
    S5_OVERRIDE_FIELDS,
    S6_EAC_METADATA_FIELDS,
    S6_OVERRIDE_FIELDS,
    SPLIT_OVERRIDE_FIELDS,
    BoundedLRU,
    DwgDiskCache,
    build_stage_keys,
    canonical_layer_mapping_key,
    canonical_sha256,
    classify_dirty_stage,
    clear_session_caches,
    deep_clone,
    get_or_convert_dwg_to_dxf,
    get_or_ingest_multifloor_dxf,
    get_session_cache_stats,
    standards_fingerprint,
    vendor_selectivity_fingerprint,
)
from cyelec.solver.network_solver import (
    _dist_m,
    _nearest_graph_node,
    _pt_key,
    compute_radial_distributed_metrics,
    compute_ring_kirchhoff_metrics,
)
from cyelec.standards_loader import clear_standards_cache, load_standards, resolve_standards_dir
from cyelec.synth.benchmarks import generate_benchmark_dxf
from cyelec.synth.sample_plan import build_cyprus_3bed_model, generate_cyprus_3bed_dxf


def _dump_normalized(res: Phase2DesignResult) -> dict[str, Any]:
    """Dump Phase2DesignResult with only the non-deterministic UTC timestamp normalized."""
    data = res.model_dump()
    data["design"]["provenance"]["timestamp_utc"] = "NORMALIZED"
    return data


def _assert_equal_with_nan(actual: Any, expected: Any, path: str = "root") -> None:
    """Recursive equality check treating float NaN == NaN (while keeping sign of 0.0 distinct)."""
    if isinstance(actual, float) and isinstance(expected, float):
        if math.isnan(actual) and math.isnan(expected):
            return
        assert actual == expected, f"Mismatch at {path}: {actual!r} != {expected!r}"
        return
    if type(actual) is not type(expected):
        raise AssertionError(f"Type mismatch at {path}: {type(actual)} != {type(expected)}")
    if isinstance(actual, dict):
        assert list(actual.keys()) == list(expected.keys()), (
            f"Dict keys mismatch at {path}: {list(actual.keys())} != {list(expected.keys())}"
        )
        for k in actual:
            _assert_equal_with_nan(actual[k], expected[k], f"{path}.{k}")
        return
    if isinstance(actual, list):
        assert len(actual) == len(expected), (
            f"List len mismatch at {path}: {len(actual)} != {len(expected)}"
        )
        for idx, (a, e) in enumerate(zip(actual, expected, strict=True)):
            _assert_equal_with_nan(a, e, f"{path}[{idx}]")
        return
    assert actual == expected, f"Mismatch at {path}: {actual!r} != {expected!r}"


def _make_fake_converter(
    payload: bytes = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n",
    *,
    suffix_tag: str = "",
    ver_label: str = "R2018",
    calls: list[Path] | None = None,
    fail_with: Exception | None = None,
) -> Any:
    def _convert(
        dwg_path: Path, out_dir: Path, *, timeout_s: float = 60.0
    ) -> tuple[Path, ReviewFlag]:
        _ = timeout_s
        if calls is not None:
            calls.append(dwg_path)
        if fail_with is not None:
            raise fail_with
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{dwg_path.stem}{suffix_tag}.dxf"
        out_path.write_bytes(payload)
        flag = ReviewFlag(
            code="DWG_CONVERTED_VIA_SUBPROCESS",
            severity=ReviewSeverity.INFO,
            category="geometry",
            message=(
                f"Converted native AutoCAD '{dwg_path.name}' to {ver_label} DXF via isolated "
                "subprocess 'dwg2dxf'. Verify converted layers and scale on floorplan overlay."
            ),
            requires_etek_signoff=False,
        )
        return out_path, flag

    return _convert


def _make_oversized_building() -> BuildingModel:
    """Create a sprawling wing house triggering lighting (>95 m) and 2-pass ring (>120 m) splits."""
    rooms: list[Room] = []
    walls: list[WallSegment] = []
    for idx, x0 in enumerate((0.0, 75_000.0), start=1):
        poly = [
            Point2D(x_mm=x0, y_mm=0.0),
            Point2D(x_mm=x0 + 4_000.0, y_mm=0.0),
            Point2D(x_mm=x0 + 4_000.0, y_mm=4_000.0),
            Point2D(x_mm=x0, y_mm=4_000.0),
        ]
        rooms.append(
            Room(
                id=f"R{idx}",
                raw_label=f"Bedroom {idx}",
                normalized_type=RoomType.BEDROOM,
                area_m2=16.0,
                polygon_mm=poly,
                floor="GF",
            )
        )
        for edge_i in range(4):
            walls.append(
                WallSegment(
                    id=f"W{idx}_{edge_i}",
                    start=poly[edge_i],
                    end=poly[(edge_i + 1) % 4],
                    is_exterior=edge_i in (0, 2),
                )
            )
    corr_poly = [
        Point2D(x_mm=0.0, y_mm=4_000.0),
        Point2D(x_mm=79_000.0, y_mm=4_000.0),
        Point2D(x_mm=79_000.0, y_mm=5_500.0),
        Point2D(x_mm=0.0, y_mm=5_500.0),
    ]
    rooms.append(
        Room(
            id="R3",
            raw_label="Corridor",
            normalized_type=RoomType.CORRIDOR,
            area_m2=20.0,
            polygon_mm=corr_poly,
            floor="GF",
        )
    )
    for edge_i in range(4):
        walls.append(
            WallSegment(
                id=f"WC_{edge_i}",
                start=corr_poly[edge_i],
                end=corr_poly[(edge_i + 1) % 4],
                is_exterior=edge_i == 2,
            )
        )
    return BuildingModel(
        project_name="Long Wing House",
        building_type=BuildingType.INDEPENDENT_HOUSE,
        total_floor_area_m2=52.0,
        rooms=rooms,
        walls=walls,
        db_anchor=DistributionBoardAnchor(id="DB1", location_mm=Point2D(x_mm=500.0, y_mm=4_500.0)),
    )


@pytest.fixture(autouse=True)
def _clean_caches() -> Any:
    clear_session_caches()
    yield
    clear_session_caches()


# ---------------------------------------------------------------------------
# 1. DWG Disk LRU Cache (P2-A1)
# ---------------------------------------------------------------------------


def test_dwg_disk_cache_hit_miss_suffix_and_flag_rewrite(tmp_path: Path) -> None:
    cache_dir = tmp_path / "dwg_cache"
    cache = DwgDiskCache(cache_dir=cache_dir, max_entries=4, max_total_bytes=4096)
    assert DEFAULT_DWG_CACHE_MAX_BYTES <= 32 * 1024 * 1024

    dwg_a = tmp_path / "villa_alpha.dwg"
    dwg_b = tmp_path / "villa_beta.dwg"
    dwg_a.write_bytes(b"AC1032_IDENTICAL_BYTES")
    dwg_b.write_bytes(b"AC1032_IDENTICAL_BYTES")

    payload = b"0\nSECTION\n2\nENTITIES\n0\nLINE\n0\nENDSEC\n0\nEOF\n"
    calls: list[Path] = []
    conv = _make_fake_converter(payload, suffix_tag="_r2013", ver_label="R2013", calls=calls)

    out1, flag1 = cache.get_or_convert(dwg_a, tmp_path / "out1", convert_fn=conv, converter_key="k")
    assert len(calls) == 1
    assert out1.name == "villa_alpha_r2013.dxf"
    assert out1.read_bytes() == payload
    assert "'villa_alpha.dwg'" in flag1.message
    assert stat.S_IMODE(os.stat(cache_dir).st_mode) == 0o700

    # Same bytes under a different filename hits cache, preserves _r2013 suffix, rewrites flag.
    out2, flag2 = cache.get_or_convert(dwg_b, tmp_path / "out2", convert_fn=conv, converter_key="k")
    assert len(calls) == 1
    assert out2.name == "villa_beta_r2013.dxf"
    assert out2.read_bytes() == payload
    assert "'villa_beta.dwg'" in flag2.message
    assert "'villa_alpha.dwg'" not in flag2.message

    # Mutating returned ReviewFlag must never poison cached entry.
    flag2.message = "MUTATED"
    _, flag3 = cache.get_or_convert(dwg_a, tmp_path / "out3", convert_fn=conv, converter_key="k")
    assert "'villa_alpha.dwg'" in flag3.message
    st = cache.stats()
    assert st["hits"] == 2
    assert st["misses"] == 1
    assert st["entries"] == 1
    assert st["total_bytes"] == len(payload)


def test_dwg_disk_cache_eviction_by_entries_bytes_and_oversized_skip(tmp_path: Path) -> None:
    cache_dir = tmp_path / "cache"
    cache = DwgDiskCache(cache_dir=cache_dir, max_entries=2, max_total_bytes=100)
    calls: list[Path] = []

    p1 = b"A" * 40
    p2 = b"B" * 40
    p3 = b"C" * 40
    big = b"Z" * 150

    d1, d2, d3, d_big = (tmp_path / f"f{i}.dwg" for i in range(4))
    d1.write_bytes(b"1")
    d2.write_bytes(b"2")
    d3.write_bytes(b"3")
    d_big.write_bytes(b"BIG")

    cache.get_or_convert(
        d1, tmp_path / "o1", convert_fn=_make_fake_converter(p1, calls=calls), converter_key="k"
    )
    cache.get_or_convert(
        d2, tmp_path / "o2", convert_fn=_make_fake_converter(p2, calls=calls), converter_key="k"
    )
    assert cache.stats()["entries"] == 2
    assert cache.stats()["total_bytes"] == 80

    # Oversized single DXF (> max_total_bytes) skips caching without evicting valid entries.
    out_big, _ = cache.get_or_convert(
        d_big,
        tmp_path / "ob",
        convert_fn=_make_fake_converter(big, calls=calls),
        converter_key="k",
    )
    assert out_big.read_bytes() == big
    assert cache.stats()["entries"] == 2
    assert cache.stats()["total_bytes"] == 80

    # Inserting d3 (40 B -> 120 B > 100 B & 3 > 2) evicts LRU d1.
    cache.get_or_convert(
        d3, tmp_path / "o3", convert_fn=_make_fake_converter(p3, calls=calls), converter_key="k"
    )
    st = cache.stats()
    assert st["entries"] == 2
    assert st["total_bytes"] == 80
    assert st["evictions"] >= 1
    assert len(list(cache_dir.glob("*.dxf"))) == 2

    # Byte-cap only eviction (max_entries=10, max_total_bytes=60)
    byte_cache = DwgDiskCache(cache_dir=tmp_path / "bcache", max_entries=10, max_total_bytes=60)
    byte_cache.get_or_convert(
        d1, tmp_path / "bo1", convert_fn=_make_fake_converter(b"X" * 35), converter_key="k"
    )
    byte_cache.get_or_convert(
        d2, tmp_path / "bo2", convert_fn=_make_fake_converter(b"Y" * 35), converter_key="k"
    )
    bst = byte_cache.stats()
    assert bst["entries"] == 1
    assert bst["total_bytes"] == 35
    assert bst["evictions"] == 1


def test_dwg_disk_cache_symlink_rejection_missing_recovery_and_error_non_poison(
    tmp_path: Path,
) -> None:
    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    link_dir = tmp_path / "link_cache"
    link_dir.symlink_to(real_dir)

    dwg = tmp_path / "sample.dwg"
    dwg.write_bytes(b"AC1032_SYMLINK")
    calls: list[Path] = []
    conv = _make_fake_converter(b"DXF_OK", calls=calls)

    sym_cache = DwgDiskCache(cache_dir=link_dir, max_entries=4, max_total_bytes=4096)
    out, _ = sym_cache.get_or_convert(dwg, tmp_path / "o_sym", convert_fn=conv, converter_key="k")
    assert out.read_bytes() == b"DXF_OK"
    assert sym_cache.stats()["entries"] == 0
    assert list(real_dir.iterdir()) == []

    # Converter error must never poison cache.
    cdir = tmp_path / "good_cache"
    cache = DwgDiskCache(cache_dir=cdir, max_entries=4, max_total_bytes=4096)
    with pytest.raises(ValueError, match="boom"):
        cache.get_or_convert(
            dwg,
            tmp_path / "o_err",
            convert_fn=_make_fake_converter(fail_with=ValueError("boom")),
            converter_key="k",
        )
    assert cache.stats()["entries"] == 0

    # Populate, then delete cached file on disk -> recovers transparently.
    calls.clear()
    cache.get_or_convert(dwg, tmp_path / "o1", convert_fn=conv, converter_key="k")
    assert len(calls) == 1
    cached_files = list(cdir.glob("*.dxf"))
    assert len(cached_files) == 1
    cached_files[0].unlink()
    out_rec, _ = cache.get_or_convert(dwg, tmp_path / "o2", convert_fn=conv, converter_key="k")
    assert out_rec.read_bytes() == b"DXF_OK"
    assert len(calls) == 2

    # Truncate cached file to 0 bytes -> evicts & reconverts.
    cached_files = list(cdir.glob("*.dxf"))
    cached_files[0].write_bytes(b"")
    out_rec2, _ = cache.get_or_convert(dwg, tmp_path / "o3", convert_fn=conv, converter_key="k")
    assert out_rec2.read_bytes() == b"DXF_OK"
    assert len(calls) == 3

    # Replace cached file with a symlink -> rejects via O_NOFOLLOW & does not follow!
    secret = tmp_path / "secret.txt"
    secret.write_bytes(b"DO_NOT_LEAK")
    cached_file = list(cdir.glob("*.dxf"))[0]
    cached_file.unlink()
    cached_file.symlink_to(secret)
    out_rec3, _ = cache.get_or_convert(dwg, tmp_path / "o4", convert_fn=conv, converter_key="k")
    assert out_rec3.read_bytes() == b"DXF_OK"
    assert secret.read_bytes() == b"DO_NOT_LEAK"
    assert len(calls) == 4


def test_dwg_disk_cache_concurrency(tmp_path: Path) -> None:
    cache = DwgDiskCache(cache_dir=tmp_path / "conc", max_entries=8, max_total_bytes=64 * 1024)
    dwg = tmp_path / "shared.dwg"
    dwg.write_bytes(b"AC1032_SHARED")
    payload = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
    conv = _make_fake_converter(payload)

    def _worker(idx: int) -> bytes:
        p, _ = cache.get_or_convert(
            dwg, tmp_path / f"w_{idx}", convert_fn=conv, converter_key="k"
        )
        return p.read_bytes()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_worker, range(16)))
    assert all(r == payload for r in results)
    assert cache.stats()["entries"] == 1
    assert not list((tmp_path / "conc").glob(".tmp_*"))


def test_dwg_disk_cache_real_fixture_avoids_double_conversion(tmp_path: Path) -> None:
    fixture = (
        Path(__file__).resolve().parents[1]
        / "fixtures"
        / "real_cad"
        / "cyprus_minimal_house.dwg"
    )
    if not fixture.is_file():
        candidates = list((Path(__file__).resolve().parents[1] / "fixtures").rglob("*.dwg"))
        if not candidates:
            pytest.skip("No .dwg fixture found")
        fixture = candidates[0]
    if not dwg_bridge.is_dwg_converter_available():
        pytest.skip("No external DWG converter CLI available")

    clear_session_caches()
    p2 = run_phase2_pipeline(fixture)
    stats_after_solve = get_session_cache_stats()["dwg_disk"]
    assert stats_after_solve["entries"] == 1
    assert stats_after_solve["misses"] == 1

    # export_phase3_deliverables converts the same .dwg via disk cache -> HIT, zero 2nd convert!
    export_phase3_deliverables(
        p2,
        tmp_path / "pack",
        export_pdf=False,
        allowed_underlay_dir=fixture.parent,
    )
    stats_after_export = get_session_cache_stats()["dwg_disk"]
    assert stats_after_export["hits"] >= 1
    assert stats_after_export["misses"] == 1


def test_get_or_convert_dwg_bypass_when_monkeypatched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dwg = tmp_path / "p.dwg"
    dwg.write_bytes(b"FAKE")
    calls: list[Path] = []
    fake = _make_fake_converter(b"PATCHED", calls=calls)
    monkeypatch.setattr(dwg_bridge, "convert_dwg_to_dxf", fake)

    get_or_convert_dwg_to_dxf(dwg, tmp_path / "o1", convert_fn=dwg_bridge.convert_dwg_to_dxf)
    get_or_convert_dwg_to_dxf(dwg, tmp_path / "o2", convert_fn=dwg_bridge.convert_dwg_to_dxf)
    assert len(calls) == 2
    assert get_session_cache_stats()["dwg_disk"]["entries"] == 0


# ---------------------------------------------------------------------------
# 2. Canonical Fingerprinting, Layer Mapping & S0 Ingest / Multi-Floor Cache
# ---------------------------------------------------------------------------


def test_canonical_sha256_edge_cases() -> None:
    # Distinct non-finite floats vs None
    digests = {
        canonical_sha256(None),
        canonical_sha256(float("nan")),
        canonical_sha256(float("inf")),
        canonical_sha256(float("-inf")),
        canonical_sha256(0.0),
        canonical_sha256(-0.0),
        canonical_sha256(0),
        canonical_sha256(False),
        canonical_sha256(True),
        canonical_sha256(1),
    }
    assert len(digests) == 10

    # Dict insertion order invariance
    assert canonical_sha256({"a": 1, "b": 2}) == canonical_sha256({"b": 2, "a": 1})

    # Lone UTF-16 surrogates never raise and remain distinct
    s1 = canonical_sha256("Bath\ud800")
    s2 = canonical_sha256("Bath\ud801")
    s3 = canonical_sha256("Bath\ufffd")
    assert len({s1, s2, s3}) == 3

    # Layer mapping canonicalization (None == empty, [""] remains distinct/truthy!)
    assert canonical_layer_mapping_key(None) == canonical_layer_mapping_key(DxfLayerMapping())
    assert canonical_layer_mapping_key(
        DxfLayerMapping(rooms=[" A-ROOM ", "a-room"])
    ) == canonical_layer_mapping_key(DxfLayerMapping(rooms=["A-ROOM"]))
    assert canonical_layer_mapping_key(
        DxfLayerMapping(rooms=[""])
    ) != canonical_layer_mapping_key(DxfLayerMapping())


def test_s0_dxf_ingest_cache_temp_dirs_mapping_standards_and_isolation(tmp_path: Path) -> None:
    d1 = tmp_path / "req_1" / "house.dxf"
    d2 = tmp_path / "req_2" / "house.dxf"
    d3 = tmp_path / "req_3" / "renamed_house.dxf"
    d1.parent.mkdir()
    d2.parent.mkdir()
    d3.parent.mkdir()
    generate_cyprus_3bed_dxf(d1)
    shutil.copyfile(d1, d2)
    shutil.copyfile(d1, d3)

    r1 = run_phase2_pipeline(d1)
    assert r1.design.building.source_file == str(d1)
    assert get_session_cache_stats()["s0_file"]["misses"] == 1

    # Same bytes + basename in a brand-new temp dir -> S0 hit & live source_file updated!
    r2 = run_phase2_pipeline(d2, layer_mapping=DxfLayerMapping())
    assert r2.design.building.source_file == str(d2)
    assert get_session_cache_stats()["s0_file"]["hits"] == 1

    # Mutate returned r2 building -> must not poison cache!
    orig_label = r1.design.building.rooms[0].raw_label
    r2.design.building.rooms[0].raw_label = "POISONED_ROOM"
    r2b = run_phase2_pipeline(d2)
    assert r2b.design.building.rooms[0].raw_label == orig_label

    # Different basename -> S0 miss (stem feeds default project_name/source_hint)
    r3 = run_phase2_pipeline(d3)
    assert r3.design.building.source_file == str(d3)
    assert get_session_cache_stats()["s0_file"]["misses"] == 2

    # Truthy empty-string layer mapping [""] != None -> distinct key
    run_phase2_pipeline(d1, layer_mapping=DxfLayerMapping(text=[""]))
    assert get_session_cache_stats()["s0_file"]["misses"] == 3

    # tier2_fallback callable bypasses S0 cache
    before = get_session_cache_stats()["s0_file"]
    run_phase2_pipeline(d1, tier2_fallback=lambda _lbl: None)
    after = get_session_cache_stats()["s0_file"]
    assert after["hits"] == before["hits"]
    assert after["misses"] == before["misses"]

    # Custom standards_dir with edited YAML (same standards_version) invalidates S0 & downstream
    custom_std = tmp_path / "custom_standards"
    shutil.copytree(resolve_standards_dir(None), custom_std)
    boq_yaml = custom_std / "cyprus_boq_rates.yaml"
    txt = boq_yaml.read_text(encoding="utf-8")
    boq_yaml.write_text(txt.replace("vat_rate: 0.19", "vat_rate: 0.21", 1), encoding="utf-8")
    clear_standards_cache()
    try:
        r_std = run_phase2_pipeline(d1, standards_dir=custom_std)
        assert get_session_cache_stats()["s0_file"]["misses"] == 4
        assert r_std.design.boq is not None and r1.design.boq is not None
        assert r_std.design.boq.vat_rate == pytest.approx(0.21)
    finally:
        clear_standards_cache()


def test_multifloor_identical_bytes_cache_restores_distinct_live_source_files(
    tmp_path: Path,
) -> None:
    src = tmp_path / "base.dxf"
    generate_cyprus_3bed_dxf(src)
    dxf_bytes = src.read_bytes()

    dir1 = tmp_path / "mf1"
    dir2 = tmp_path / "mf2"
    dir1.mkdir()
    dir2.mkdir()
    gf1, f1_1 = dir1 / "floor_00.dxf", dir1 / "floor_01.dxf"
    gf2, f1_2 = dir2 / "floor_00.dxf", dir2 / "floor_01.dxf"
    for p in (gf1, f1_1, gf2, f1_2):
        p.write_bytes(dxf_bytes)

    orig_fn = api_workers.ingest_multi_floor_dxf
    m1, _ = get_or_ingest_multifloor_dxf(
        [("GF", gf1), ("1F", f1_1)], ingest_fn=orig_fn, orig_ingest_fn=orig_fn
    )
    assert get_session_cache_stats()["s0_multifloor"]["misses"] == 1
    assert [u.source_file for u in m1.floor_underlays] == [str(gf1), str(f1_1)]

    m2, _ = get_or_ingest_multifloor_dxf(
        [("GF", gf2), ("1F", f1_2)], ingest_fn=orig_fn, orig_ingest_fn=orig_fn
    )
    assert get_session_cache_stats()["s0_multifloor"]["hits"] == 1
    assert m2.source_file == f"{gf2},{f1_2}"
    assert [u.source_file for u in m2.floor_underlays] == [str(gf2), str(f1_2)]


# ---------------------------------------------------------------------------
# 3. Exhaustive Dirty-Stage Classification & Fail-Safe
# ---------------------------------------------------------------------------


def test_all_design_overrides_and_eac_metadata_fields_classified() -> None:
    ov_fields = set(DesignOverrides.model_fields.keys())
    assert len(ov_fields) == 47
    assert ov_fields == ALL_KNOWN_OVERRIDE_FIELDS

    buckets = [
        S1_OVERRIDE_FIELDS,
        S2_OVERRIDE_FIELDS,
        S3_OVERRIDE_FIELDS,
        S4_OVERRIDE_FIELDS,
        S5_OVERRIDE_FIELDS,
        S6_OVERRIDE_FIELDS,
        SPLIT_OVERRIDE_FIELDS,
    ]
    assert sum(len(b) for b in buckets) == len(ov_fields)
    assert "cad_layers" in S6_OVERRIDE_FIELDS
    assert "room_label_overrides" in S6_OVERRIDE_FIELDS
    assert "device_label_overrides" in S6_OVERRIDE_FIELDS
    assert "board_overrides" in S3_OVERRIDE_FIELDS

    meta_fields = set(EacProjectMetadata.model_fields.keys())
    assert len(meta_fields) == 22
    assert meta_fields == ALL_KNOWN_EAC_METADATA_FIELDS
    assert S4_EAC_METADATA_FIELDS.isdisjoint(S6_EAC_METADATA_FIELDS)

    assert classify_dirty_stage(None, None) == "NONE"
    assert classify_dirty_stage(None, DesignOverrides()) == "S6"
    assert classify_dirty_stage(
        DesignOverrides(), DesignOverrides(eac_profile=EacProfile.EAC_18TH_A2)
    ) == "S1"
    assert classify_dirty_stage(
        DesignOverrides(),
        DesignOverrides(db_location_override_mm=Point2D(x_mm=1000.0, y_mm=1000.0)),
    ) == "S2"
    assert classify_dirty_stage(
        DesignOverrides(), DesignOverrides(pv_capacity_kva=5.0)
    ) == "S3"
    assert classify_dirty_stage(
        DesignOverrides(),
        DesignOverrides(
            circuit_overrides={"C1": CircuitOverride(circuit_id="C1", board_id="DB-1F")}
        ),
    ) == "S3"
    assert classify_dirty_stage(
        DesignOverrides(),
        DesignOverrides(
            circuit_overrides={"C1": CircuitOverride(circuit_id="C1", breaker_in_a=20)}
        ),
    ) == "S4"
    assert classify_dirty_stage(
        DesignOverrides(), DesignOverrides(ambient_temp_c=45)
    ) == "S4"
    assert classify_dirty_stage(
        DesignOverrides(),
        DesignOverrides(eac_metadata=EacProjectMetadata(supply_connection_type="overhead")),
    ) == "S4"
    assert classify_dirty_stage(
        DesignOverrides(), DesignOverrides(tender_boq_blank_rates=True)
    ) == "S5"
    assert classify_dirty_stage(
        DesignOverrides(), DesignOverrides(device_rotation_overrides_deg={"D1": 90.0})
    ) == "S6"
    assert classify_dirty_stage(
        DesignOverrides(),
        DesignOverrides(eac_metadata=EacProjectMetadata(owner_name="Costas")),
    ) == "S6"


def test_unknown_override_field_fails_safe_to_s1(monkeypatch: pytest.MonkeyPatch) -> None:
    patched_fields = dict(DesignOverrides.model_fields)
    patched_fields["future_unclassified_flag"] = patched_fields["notes"]
    monkeypatch.setattr(DesignOverrides, "model_fields", patched_fields)

    ov1 = DesignOverrides()
    ov2 = DesignOverrides()
    object.__setattr__(ov1, "future_unclassified_flag", "alpha")
    object.__setattr__(ov2, "future_unclassified_flag", "beta")
    assert classify_dirty_stage(ov1, ov2) == "S1"


# ---------------------------------------------------------------------------
# 4. Incremental S0..S6 Exact Parity & Stage-Skip Stats
# ---------------------------------------------------------------------------


def test_incremental_stage_transitions_parity_and_stats() -> None:
    bldg = build_cyprus_3bed_model()
    base = run_phase2_pipeline(bldg)
    cold_base = run_phase2_pipeline(bldg, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(base), _dump_normalized(cold_base))

    first_dev = base.spatial.devices[0]
    first_cid = base.design.circuits[0].spec.circuit_id
    first_room = bldg.rooms[0]
    other_room = next(r for r in bldg.rooms if r.normalized_type == RoomType.BEDROOM)

    # S6: None -> DesignOverrides() (hits S5, updates overrides_applied!)
    st0 = get_session_cache_stats()
    r_empty = run_phase2_pipeline(bldg, overrides=DesignOverrides())
    st1 = get_session_cache_stats()
    assert r_empty.design.provenance.overrides_applied is True
    assert base.design.provenance.overrides_applied is False
    assert st1["s5"]["hits"] == st0["s5"]["hits"] + 1
    assert st1["s6_hits"]["hits"] == st0["s6_hits"]["hits"] + 1
    assert st1["s4"]["misses"] == st0["s4"]["misses"]
    _assert_equal_with_nan(
        _dump_normalized(r_empty),
        _dump_normalized(run_phase2_pipeline(bldg, overrides=DesignOverrides(), use_cache=False)),
    )

    # S6: display metadata + rotation -> hits S5, zero S1..S4 misses!
    ov_s6 = DesignOverrides(
        device_rotation_overrides_deg={first_dev.device_id: 270.0},
        report_language=ReportLanguage.EL,
        paper_size="A2",
        drawing_scale="1:50",
        branding=TenantBranding(firm_name="Kypros MEP Ltd", engineer_name="N. Georgiou"),
        notes="Draft rev 2",
        eac_metadata=EacProjectMetadata(
            district="Nicosia", owner_name="Elena", measured_ze_ohm=0.32
        ),
    )
    st_before = get_session_cache_stats()
    r_s6 = run_phase2_pipeline(bldg, overrides=ov_s6)
    st_after = get_session_cache_stats()
    assert st_after["s5"]["hits"] == st_before["s5"]["hits"] + 1
    assert st_after["s4"]["misses"] == st_before["s4"]["misses"]
    _assert_equal_with_nan(
        _dump_normalized(r_s6),
        _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_s6, use_cache=False)),
    )

    # S5: BOQ overrides -> hits S4, zero S1..S3 misses!
    for ov_s5 in (
        DesignOverrides(boq_rate_overrides=BoqRateOverrides(cable_eur_per_m={"2.5": 3.75})),
        DesignOverrides(boq_pricing_mode="cyprus_per_point"),
        DesignOverrides(tender_boq_blank_rates=True),
    ):
        st_b = get_session_cache_stats()
        inc = run_phase2_pipeline(bldg, overrides=ov_s5)
        st_a = get_session_cache_stats()
        assert st_a["s4"]["hits"] == st_b["s4"]["hits"] + 1
        assert st_a["s3"]["misses"] == st_b["s3"]["misses"]
        _assert_equal_with_nan(
            _dump_normalized(inc),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_s5, use_cache=False)),
        )

    # S4: circuit_overrides, ambient_temp_c, earthing, grouping, supply_connection_type -> hit S3!
    for ov_s4 in (
        DesignOverrides(
            circuit_overrides={
                first_cid: CircuitOverride(circuit_id=first_cid, breaker_in_a=16, cable_mm2=4.0)
            }
        ),
        DesignOverrides(ambient_temp_c=45),
        DesignOverrides(ambient_temp_c=35),
        DesignOverrides(earthing_system=EarthingSystem.TN_S, ze_or_ra_ohm=0.35),
        DesignOverrides(containment_grouping_mode="enclosed_trunking"),
        DesignOverrides(apply_corridor_grouping=True),
        DesignOverrides(eac_metadata=EacProjectMetadata(supply_connection_type="overhead")),
        DesignOverrides(circuit_tag_style="sequential", tt_main_rcd_ma=300),
    ):
        st_b = get_session_cache_stats()
        inc = run_phase2_pipeline(bldg, overrides=ov_s4)
        st_a = get_session_cache_stats()
        assert st_a["s3"]["hits"] == st_b["s3"]["hits"] + 1
        assert st_a["s2"]["misses"] == st_b["s2"]["misses"]
        _assert_equal_with_nan(
            _dump_normalized(inc),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_s4, use_cache=False)),
        )

    # S3: move, custom, delete, circuit tree, PV -> hit S2!
    for ov_s3 in (
        DesignOverrides(
            moved_devices_mm={
                first_dev.device_id: Point2D(
                    x_mm=first_dev.location_mm.x_mm + 200.0, y_mm=first_dev.location_mm.y_mm
                )
            }
        ),
        DesignOverrides(deleted_device_ids=[first_dev.device_id]),
        DesignOverrides(
            custom_devices=[
                CustomDeviceSpec(
                    device_id="CUST_1",
                    device_type="socket_twin",
                    x_mm=first_room.centroid_mm().x_mm,
                    y_mm=first_room.centroid_mm().y_mm,
                )
            ]
        ),
        DesignOverrides(
            custom_sub_boards=[CustomSubBoardSpec(board_id="SDB-AUX", floor="GF")],
            circuit_overrides={
                first_cid: CircuitOverride(circuit_id=first_cid, board_id="SDB-AUX")
            },
        ),
        DesignOverrides(
            custom_circuits=[
                CustomCircuitSpec(
                    circuit_id="C_SPA",
                    description="Garden Spa Pump",
                    connected_load_w=2400.0,
                )
            ]
        ),
        DesignOverrides(switch_group_overrides={first_dev.device_id: "b"}),
        DesignOverrides(pv_capacity_kva=6.0),
    ):
        st_b = get_session_cache_stats()
        inc = run_phase2_pipeline(bldg, overrides=ov_s3)
        st_a = get_session_cache_stats()
        assert st_a["s2"]["hits"] == st_b["s2"]["hits"] + 1
        assert st_a["s1"]["misses"] == st_b["s1"]["misses"]
        _assert_equal_with_nan(
            _dump_normalized(inc),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_s3, use_cache=False)),
        )

    # S2: DB move, ceiling height, anchor override, residential_brief -> hit S1!
    for ov_s2 in (
        DesignOverrides(
            db_location_override_mm=Point2D(
                x_mm=bldg.db_anchor.location_mm.x_mm + 300.0,
                y_mm=bldg.db_anchor.location_mm.y_mm,
            )
        ),
        DesignOverrides(room_ceiling_overrides_mm={first_room.id: 3200.0}),
        DesignOverrides(
            meter_location_override_mm=Point2D(x_mm=100.0, y_mm=100.0),
            earth_pit_location_override_mm=Point2D(x_mm=200.0, y_mm=100.0),
            telecom_location_override_mm=Point2D(x_mm=300.0, y_mm=100.0),
        ),
        DesignOverrides(residential_brief=ResidentialSystemsBrief(include_pool=True)),
    ):
        st_b = get_session_cache_stats()
        inc = run_phase2_pipeline(bldg, overrides=ov_s2)
        st_a = get_session_cache_stats()
        assert st_a["s1"]["hits"] == st_b["s1"]["hits"] + 1
        _assert_equal_with_nan(
            _dump_normalized(inc),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_s2, use_cache=False)),
        )

    # S1: room_type_overrides & eac_profile -> exact parity (incl. flag ordering!)
    for ov_s1 in (
        DesignOverrides(room_type_overrides={other_room.id: RoomType.BATHROOM}),
        DesignOverrides(eac_profile=EacProfile.EAC_18TH_A2),
        DesignOverrides(
            room_type_overrides={other_room.id: RoomType.BATHROOM},
            room_ceiling_overrides_mm={other_room.id: 3100.0},
            db_location_override_mm=Point2D(x_mm=1500.0, y_mm=1500.0),
        ),
    ):
        inc = run_phase2_pipeline(bldg, overrides=ov_s1)
        cold = run_phase2_pipeline(bldg, overrides=ov_s1, use_cache=False)
        _assert_equal_with_nan(_dump_normalized(inc), _dump_normalized(cold))


def test_s3_auto_split_protected_ids_soundness_both_directions() -> None:
    bldg = _make_oversized_building()
    cold_unprotected = run_phase2_pipeline(bldg, use_cache=False)
    split_flags = [
        f
        for f in cold_unprotected.spatial.flags
        if f.code == "CIRCUIT_AUTO_SPLIT_FOR_PRACTICABILITY"
    ]
    assert split_flags, "Oversized fixture must trigger at least one auto-split"

    # Protect C1..C4 first (reverse order: start protected, then remove protection!)
    ov_protect = DesignOverrides(
        circuit_overrides={
            f"C{i}": CircuitOverride(circuit_id=f"C{i}", breaker_in_a=10) for i in range(1, 5)
        }
    )
    inc_prot = run_phase2_pipeline(bldg, overrides=ov_protect)
    cold_prot = run_phase2_pipeline(bldg, overrides=ov_protect, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(inc_prot), _dump_normalized(cold_prot))

    # Removing protection MUST miss S3 and split identically to cold (incl. 2nd pass)!
    inc_unprot = run_phase2_pipeline(bldg)
    _assert_equal_with_nan(_dump_normalized(inc_unprot), _dump_normalized(cold_unprotected))
    assert len(split_flags) >= 2

    # Tweaking breaker_in_a on the protected set hits the cached protected S3 variant!
    st_prot_b = get_session_cache_stats()["s3"]
    ov_protect_tweak = DesignOverrides(
        circuit_overrides={
            f"C{i}": CircuitOverride(circuit_id=f"C{i}", breaker_in_a=16) for i in range(1, 5)
        }
    )
    inc_prot_2 = run_phase2_pipeline(bldg, overrides=ov_protect_tweak)
    assert get_session_cache_stats()["s3"]["hits"] == st_prot_b["hits"] + 1
    _assert_equal_with_nan(
        _dump_normalized(inc_prot_2),
        _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_protect_tweak, use_cache=False)),
    )

    # Adding override on a NON-oversized key hits the cached unprotected S3 variant!
    st_b = get_session_cache_stats()["s3"]
    ov_safe = DesignOverrides(
        circuit_overrides={"NON_SPLIT_ID": CircuitOverride(circuit_id="NON_SPLIT_ID")}
    )
    inc_safe = run_phase2_pipeline(bldg, overrides=ov_safe)
    assert get_session_cache_stats()["s3"]["hits"] == st_b["hits"] + 1
    _assert_equal_with_nan(
        _dump_normalized(inc_safe),
        _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_safe, use_cache=False)),
    )

    # Protecting single pass-1/pass-2 split circuits stays bit-exact & bounds variant count!
    for partial_cid in ("C1", "C3", "C5"):
        ov_part = DesignOverrides(
            circuit_overrides={partial_cid: CircuitOverride(circuit_id=partial_cid)}
        )
        _assert_equal_with_nan(
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_part)),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_part, use_cache=False)),
        )
    assert get_session_cache_stats()["s3"]["entries"] <= 4


def test_s6_full_rotation_lifecycle_and_flag_ordering() -> None:
    bldg = build_cyprus_3bed_model()
    base = run_phase2_pipeline(bldg)
    devs = base.spatial.devices
    assert len(devs) >= 12
    d_keep = devs[0]
    d_del = devs[1]
    d_move = devs[2]
    d_collide = devs[3]
    c_pt = bldg.rooms[0].centroid_mm()

    shared_kwargs: dict[str, Any] = {
        "deleted_device_ids": [d_del.device_id],
        "moved_devices_mm": {
            d_move.device_id: Point2D(
                x_mm=d_move.location_mm.x_mm + 150.0, y_mm=d_move.location_mm.y_mm
            )
        },
        "custom_devices": [
            CustomDeviceSpec(
                device_id="CUST_LOCKED",
                device_type="socket_twin",
                x_mm=c_pt.x_mm,
                y_mm=c_pt.y_mm,
                wall_angle_deg=135.0,
            ),
            CustomDeviceSpec(
                device_id=d_collide.device_id,  # collides -> renamed {id}_c2
                device_type="socket_twin",
                x_mm=c_pt.x_mm + 100.0,
                y_mm=c_pt.y_mm,
            ),
            CustomDeviceSpec(
                device_id="BAD_DEV",
                device_type="not_a_real_device_type",
                x_mm=c_pt.x_mm,
                y_mm=c_pt.y_mm,
            ),
        ],
        "device_circuit_overrides": {d_keep.device_id: base.design.circuits[0].spec.circuit_id},
    }
    disambig_id = f"{d_collide.device_id}_c2"

    # Step 1: Rotate >8 devices (ellipsis), incl. same angle, near-360 -0.04 -> 360.0,
    # moved device, custom locked device, disambiguated custom device, deleted & unknown IDs!
    rot_map: dict[str, float] = {
        d_keep.device_id: d_keep.wall_angle_deg,  # same angle -> still manual + flag!
        d_move.device_id: -0.04,  # near-360 quirk -> 360.0 verbatim!
        d_del.device_id: 90.0,  # deleted -> ignored
        "UNKNOWN_XYZ": 45.0,  # unknown -> ignored
        "CUST_LOCKED": 225.0,
        disambig_id: 315.0,
    }
    for extra_d in devs[4:11]:
        rot_map[extra_d.device_id] = 180.0

    ov_rot = DesignOverrides(**shared_kwargs, device_rotation_overrides_deg=rot_map)
    r_rot = run_phase2_pipeline(bldg, overrides=ov_rot)
    cold_rot = run_phase2_pipeline(bldg, overrides=ov_rot, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(r_rot), _dump_normalized(cold_rot))

    dev_map = {d.device_id: d for d in r_rot.spatial.devices}
    assert dev_map[d_keep.device_id].rotation_is_manual is True
    assert dev_map[d_move.device_id].wall_angle_deg == 360.0
    assert dev_map[disambig_id].wall_angle_deg == 315.0
    rot_flags = [f for f in r_rot.spatial.flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    assert len(rot_flags) == 1
    assert "\u2026" in rot_flags[0].message

    # Step 2: Modify angle -> S5 hit!
    st_b = get_session_cache_stats()
    ov_mod = DesignOverrides(
        **shared_kwargs, device_rotation_overrides_deg={d_keep.device_id: 90.0}
    )
    r_mod = run_phase2_pipeline(bldg, overrides=ov_mod)
    assert get_session_cache_stats()["s5"]["hits"] == st_b["s5"]["hits"] + 1
    _assert_equal_with_nan(
        _dump_normalized(r_mod),
        _dump_normalized(run_phase2_pipeline(bldg, overrides=ov_mod, use_cache=False)),
    )

    # Step 3: Remove ALL rotations -> reverts custom locked to (135.0, True), auto/moved to False,
    # and removes DEVICE_ROTATED_BY_ENGINEER from BOTH spatial.flags and design.review_flags!
    ov_clear = DesignOverrides(**shared_kwargs, device_rotation_overrides_deg={})
    r_clear = run_phase2_pipeline(bldg, overrides=ov_clear)
    cold_clear = run_phase2_pipeline(bldg, overrides=ov_clear, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(r_clear), _dump_normalized(cold_clear))
    cleared_map = {d.device_id: d for d in r_clear.spatial.devices}
    assert cleared_map["CUST_LOCKED"].wall_angle_deg == 135.0
    assert cleared_map["CUST_LOCKED"].rotation_is_manual is True
    assert cleared_map[d_keep.device_id].wall_angle_deg == d_keep.wall_angle_deg
    assert cleared_map[d_keep.device_id].rotation_is_manual is d_keep.rotation_is_manual
    assert cleared_map[d_move.device_id].rotation_is_manual is False
    assert all(f.code != "DEVICE_ROTATED_BY_ENGINEER" for f in r_clear.spatial.flags)
    assert all(f.code != "DEVICE_ROTATED_BY_ENGINEER" for f in r_clear.design.review_flags)


def test_isolation_extra_flags_anti_spoofing_surrogates_and_nonfinite_floats() -> None:
    bldg = build_cyprus_3bed_model()
    brief = ResidentialSystemsBrief(include_pool=False)
    ov = DesignOverrides(residential_brief=brief)

    r1 = run_phase2_pipeline(bldg, overrides=ov)
    orig_angle = r1.spatial.devices[0].wall_angle_deg
    orig_len = r1.design.circuits[0].spec.length_m
    assert r1.design.boq is not None
    orig_eur = r1.design.boq.items[0].total_eur
    orig_room = r1.design.building.rooms[0].raw_label
    orig_flag_count = len(r1.spatial.flags)

    # Poison returned output AND caller's input models in place!
    r1.spatial.devices[0].wall_angle_deg = 999.0
    r1.spatial.routed_circuits[0].segments[0].length_m = 999.0
    r1.spatial.flags.append(
        ReviewFlag(
            code="POISON", severity=ReviewSeverity.BLOCKER, category="governance", message="bad"
        )
    )
    r1.design.circuits[0].spec.length_m = 999.0
    r1.design.boq.items[0].total_eur = -1.0
    r1.design.building.rooms[0].raw_label = "POISONED"
    brief.include_pool = True

    r2 = run_phase2_pipeline(
        bldg, overrides=DesignOverrides(residential_brief=ResidentialSystemsBrief())
    )
    assert r2.spatial.devices[0].wall_angle_deg == orig_angle
    assert r2.design.circuits[0].spec.length_m == orig_len
    assert r2.design.boq is not None and r2.design.boq.items[0].total_eur == orig_eur
    assert r2.design.building.rooms[0].raw_label == orig_room
    assert len(r2.spatial.flags) == orig_flag_count
    assert r2.design.residential_brief.include_pool is False

    # Caller extra_flags isolation & has_blockers
    blocker = ReviewFlag(
        code="CALLER_BLOCKER",
        severity=ReviewSeverity.BLOCKER,
        category="governance",
        message="stop",
    )
    r_blk = run_phase2_pipeline(bldg, extra_flags=[blocker])
    assert r_blk.spatial.flags[0].code == "CALLER_BLOCKER"
    assert r_blk.design.review_flags[1].code == "CALLER_BLOCKER"
    assert r_blk.design.has_blockers is True
    r_clean = run_phase2_pipeline(bldg)
    assert all(f.code != "CALLER_BLOCKER" for f in r_clean.spatial.flags)

    # Anti-spoofing: two distinct BuildingModels claiming identical source_sha256 MUST NOT collide!
    b_a = bldg.model_copy(update={"source_sha256": "deadbeef" * 8})
    b_b = bldg.model_copy(
        update={
            "source_sha256": "deadbeef" * 8,
            "pv_capacity_kva": 10.0,
            "arch_underlay_lines": [(Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=100.0, y_mm=0.0))],
            "floor_underlays": [
                FloorUnderlayRef(floor="GF", source_file="/tmp/spoof.dxf", dx_mm=0.0)
            ],
        }
    )
    ra = run_phase2_pipeline(b_a)
    rb = run_phase2_pipeline(b_b)
    assert ra.design.building.pv_capacity_kva == 0.0
    assert rb.design.building.pv_capacity_kva == 10.0
    assert rb.design.provenance.input_sha256 == "deadbeef" * 8
    assert len(rb.design.building.arch_underlay_lines) == 1

    # Lone UTF-16 surrogate in BuildingModel & Branding never crashes and matches cold!
    b_surr = deep_clone(bldg)
    b_surr.rooms[0].raw_label = "Living\ud800Room"
    ov_surr = DesignOverrides(
        branding=TenantBranding(firm_name="Firm\ud800Ltd"),
        room_ceiling_overrides_mm={b_surr.rooms[0].id: float("nan")},
    )
    rs_inc = run_phase2_pipeline(b_surr, overrides=ov_surr)
    rs_cold = run_phase2_pipeline(b_surr, overrides=ov_surr, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(rs_inc), _dump_normalized(rs_cold))

    # Empty source_sha256="", lone-surrogate source_sha256="\ud800", and arch_underlay_lines
    # with source_sha256=None all recompute provenance.input_sha256 identically to cold!
    for variant in (
        bldg.model_copy(update={"source_sha256": ""}),
        bldg.model_copy(update={"source_sha256": "\ud800"}),
        bldg.model_copy(
            update={
                "source_sha256": None,
                "source_file": "/tmp/ephemeral_test.dxf",
                "arch_underlay_lines": [
                    (Point2D(x_mm=10.0, y_mm=20.0), Point2D(x_mm=300.0, y_mm=400.0))
                ],
            }
        ),
    ):
        _assert_equal_with_nan(
            _dump_normalized(run_phase2_pipeline(variant)),
            _dump_normalized(run_phase2_pipeline(variant, use_cache=False)),
        )


def test_lru_eviction_concurrency_and_monkeypatch_bypasses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lru: BoundedLRU[str, int] = BoundedLRU(max_entries=2)
    lru.put("a", 1)
    lru.put("b", 2)
    assert lru.get("a") == 1  # promotes "a"
    lru.put("c", 3)  # evicts "b"
    assert lru.get("b") is None
    assert lru.get("a") == 1
    assert lru.get("c") == 3
    assert lru.stats()["evictions"] == 1

    # Concurrent multi-threaded solves with varying overrides share caches safely.
    bldg = build_cyprus_3bed_model()
    base = run_phase2_pipeline(bldg)
    cid = base.design.circuits[0].spec.circuit_id
    did = base.spatial.devices[0].device_id
    scenarios = [
        DesignOverrides(device_rotation_overrides_deg={did: float(i * 45)}) for i in range(4)
    ] + [
        DesignOverrides(
            circuit_overrides={cid: CircuitOverride(circuit_id=cid, breaker_in_a=a)}
        )
        for a in (10, 16, 20, 25)
    ] + [
        DesignOverrides(
            custom_circuits=[
                CustomCircuitSpec(
                    circuit_id=f"CX{i}", description=f"Extra {i}", connected_load_w=1000.0
                )
            ]
        )
        for i in range(4)
    ]
    with ThreadPoolExecutor(max_workers=6) as pool:
        outputs = list(pool.map(lambda o: run_phase2_pipeline(bldg, overrides=o), scenarios))
    for ov, out in zip(scenarios, outputs, strict=True):
        _assert_equal_with_nan(
            _dump_normalized(out),
            _dump_normalized(run_phase2_pipeline(bldg, overrides=ov, use_cache=False)),
        )

    # Monkeypatch bypass: generate_boq, assign_cyprus_circuit_tags, evaluate_fault_and_selectivity
    boq_hits: list[int] = []
    orig_boq = pipeline_mod.generate_boq
    monkeypatch.setattr(
        pipeline_mod,
        "generate_boq",
        lambda *a, **kw: (boq_hits.append(1), orig_boq(*a, **kw))[1],
    )
    run_phase2_pipeline(bldg)
    assert boq_hits == [1]
    monkeypatch.undo()

    tag_hits: list[int] = []
    orig_tags = pipeline_mod.assign_cyprus_circuit_tags
    monkeypatch.setattr(
        pipeline_mod,
        "assign_cyprus_circuit_tags",
        lambda *a, **kw: (tag_hits.append(1), orig_tags(*a, **kw))[1],
    )
    run_phase2_pipeline(bldg)
    assert tag_hits == [1]
    monkeypatch.undo()

    orig_sel = pipeline_mod.evaluate_fault_and_selectivity

    def _fake_sel(res: Any) -> Any:
        analysis, flags = orig_sel(res)
        return analysis, [
            *flags,
            ReviewFlag(
                code="SYNTH_SEL_BLK",
                severity=ReviewSeverity.BLOCKER,
                category="bs7671",
                message="injected",
            ),
        ]

    monkeypatch.setattr(pipeline_mod, "evaluate_fault_and_selectivity", _fake_sel)
    r_sel = run_phase2_pipeline(bldg)
    assert r_sel.design.has_blockers is True
    assert any(f.code == "SYNTH_SEL_BLK" for f in r_sel.design.review_flags)
    monkeypatch.undo()
    # Unpatched follow-up must NOT see the synthetic blocker (cache never poisoned!).
    r_after = run_phase2_pipeline(bldg)
    assert all(f.code != "SYNTH_SEL_BLK" for f in r_after.design.review_flags)


def test_benchmark_two_storey_parity_with_ambient_and_tree() -> None:
    bldg = generate_benchmark_dxf(BenchmarkTemplate.VILLA_2STOREY)
    ov = DesignOverrides(
        ambient_temp_c=45,
        custom_circuits=[
            CustomCircuitSpec(circuit_id="C_PUMP", description="Booster", connected_load_w=1500.0)
        ],
    )
    run_phase2_pipeline(bldg)
    inc = run_phase2_pipeline(bldg, overrides=ov)
    cold = run_phase2_pipeline(bldg, overrides=ov, use_cache=False)
    _assert_equal_with_nan(_dump_normalized(inc), _dump_normalized(cold))
    assert all(c.spec.ambient_temp_c == 45 for c in inc.design.circuits)

    # Clear ambient back to None -> restores per-circuit defaults (indoor 40 / outdoor 50)!
    inc_def = run_phase2_pipeline(
        bldg, overrides=ov.model_copy(update={"ambient_temp_c": None})
    )
    cold_def = run_phase2_pipeline(
        bldg, overrides=ov.model_copy(update={"ambient_temp_c": None}), use_cache=False
    )
    _assert_equal_with_nan(_dump_normalized(inc_def), _dump_normalized(cold_def))


# ---------------------------------------------------------------------------
# 5. Network Solver P2-D2 (10 mm Snap Counterexamples & O(N) Ring Kirchhoff)
# ---------------------------------------------------------------------------


def _ref_nearest_graph_node(graph: nx.Graph, pt: Point2D) -> tuple[int, int]:
    target = _pt_key(pt)
    if target in graph:
        return target
    best = min(
        (tuple(n) for n in graph.nodes),
        key=lambda n: _dist_m((int(n[0]), int(n[1])), target),
    )
    return (int(best[0]), int(best[1]))


def test_nearest_graph_node_all_five_counterexamples_and_edge_cases() -> None:
    # 1. Off-grid exact hit
    g1: nx.Graph = nx.Graph()
    g1.add_edge((100, 210), (103, 207))
    assert _nearest_graph_node(g1, Point2D(x_mm=103.0, y_mm=207.0)) == (103, 207)

    # 2. Off-grid non-exact closer than snapped 10 mm node
    g2: nx.Graph = nx.Graph()
    g2.add_edge((100, 210), (102, 208))
    assert _nearest_graph_node(g2, Point2D(x_mm=103.0, y_mm=207.0)) == (102, 208)

    # 3. Off-grid insertion-order tie-break
    g3: nx.Graph = nx.Graph()
    g3.add_edge((101, 209), (100, 210))
    assert _nearest_graph_node(g3, Point2D(x_mm=101.0, y_mm=210.0)) == (101, 209)

    # 4. On-grid halfway (% 10 == 5) insertion-order tie-break (both 2-corner and 4-corner)
    g4: nx.Graph = nx.Graph()
    g4.add_edge((10, 0), (0, 0))
    order4 = {(10, 0): 0, (0, 0): 1}
    assert (
        _nearest_graph_node(
            g4, Point2D(x_mm=5.0, y_mm=0.0), all_on_10mm_grid=True, node_order=order4
        )
        == (10, 0)
    )
    assert _nearest_graph_node(g4, Point2D(x_mm=5.0, y_mm=0.0), all_on_10mm_grid=True) == (10, 0)

    g4b: nx.Graph = nx.Graph()
    for node in ((10, 10), (0, 10), (10, 0), (0, 0)):
        g4b.add_node(node)
    order4b = {n: i for i, n in enumerate(g4b.nodes)}
    assert (
        _nearest_graph_node(
            g4b, Point2D(x_mm=5.0, y_mm=5.0), all_on_10mm_grid=True, node_order=order4b
        )
        == (10, 10)
    )

    # 5. Half-integer snap(pt) vs snap(target) divergence (5.4 -> tx=5, 14.6 -> tx=15)
    g5: nx.Graph = nx.Graph()
    g5.add_edge((0, 0), (10, 0))
    g5.add_edge((20, 0), (10, 0))
    order5 = {n: i for i, n in enumerate(g5.nodes)}
    for qx in (5.4, 14.6, -5.4, -14.6):
        pt = Point2D(x_mm=qx, y_mm=0.0)
        assert _nearest_graph_node(
            g5, pt, all_on_10mm_grid=True, node_order=order5
        ) == _ref_nearest_graph_node(g5, pt)

    # Negative coordinates exhaustive check around -30..30
    g_neg: nx.Graph = nx.Graph()
    for gx in (-30, -20, -10, 0, 10, 20, 30):
        for gy in (-20, -10, 0, 10, 20):
            g_neg.add_node((gx, gy))
    order_neg = {n: i for i, n in enumerate(g_neg.nodes)}
    for tx in range(-26, 27):
        for ty in range(-16, 17):
            pt = Point2D(x_mm=float(tx), y_mm=float(ty))
            assert _nearest_graph_node(
                g_neg, pt, all_on_10mm_grid=True, node_order=order_neg
            ) == _ref_nearest_graph_node(g_neg, pt)

    # Empty graph raises ValueError
    with pytest.raises(ValueError):
        _nearest_graph_node(nx.Graph(), Point2D(x_mm=0.0, y_mm=0.0))


def test_radial_metrics_off_grid_and_on_grid_exact() -> None:
    spec = CircuitSpec(
        circuit_id="C1",
        board_id="DB1",
        description="Test Radial",
        category=CircuitCategory.LIGHTING,
        topology=CircuitTopology.RADIAL,
        room_ids=["R1"],
        connected_load_w=200.0,
        diversity_factor=1.0,
        diversified_load_w=200.0,
        power_factor=0.95,
        design_current_ib_a=0.92,
        nominal_voltage_v=230.0,
        length_m=12.0,
    )
    # Off-grid nodes (non-10mm) must keep exact nearest-node behavior
    route = RoutedCircuit(
        circuit_id="C1",
        device_ids=["L1", "L2"],
        segments=[
            ConduitSegment(
                start_mm=Point2D(x_mm=0.0, y_mm=0.0),
                end_mm=Point2D(x_mm=4003.0, y_mm=0.0),
                length_m=4.0,
                edge_key="e1",
            ),
            ConduitSegment(
                start_mm=Point2D(x_mm=4003.0, y_mm=0.0),
                end_mm=Point2D(x_mm=8007.0, y_mm=0.0),
                length_m=4.0,
                edge_key="e2",
            ),
        ],
        horizontal_length_m=8.0,
        vertical_drops_m=2.0,
        total_routed_length_m=10.0,
    )
    devs = [
        PlacedDevice(
            device_id="L1",
            room_id="R1",
            device_type=DeviceType.LUMINAIRE,
            label="L1",
            location_mm=Point2D(x_mm=4002.0, y_mm=0.0),
            mounting_height_mm=2900.0,
            circuit_id="C1",
        ),
        PlacedDevice(
            device_id="L2",
            room_id="R1",
            device_type=DeviceType.LUMINAIRE,
            label="L2",
            location_mm=Point2D(x_mm=8008.0, y_mm=0.0),
            mounting_height_mm=2900.0,
            circuit_id="C1",
        ),
    ]
    m = compute_radial_distributed_metrics(spec, Point2D(x_mm=0.0, y_mm=0.0), route, devs)
    assert m.worst_case_node_id == "L2"
    assert 0.25 <= m.distributed_vd_factor <= 1.0


def _make_ring_spec(ib_a: float = 32.0) -> CircuitSpec:
    spec = CircuitSpec(
        circuit_id="CR1",
        board_id="DB1",
        description="Ring",
        category=CircuitCategory.SOCKET_RING,
        topology=CircuitTopology.RING_FINAL,
        room_ids=["R1"],
        connected_load_w=7360.0,
        diversity_factor=1.0,
        diversified_load_w=7360.0,
        power_factor=1.0,
        design_current_ib_a=ib_a if ib_a > 0.0 else 32.0,
        nominal_voltage_v=230.0,
        length_m=40.0,
    )
    if ib_a <= 0.0:
        return spec.model_copy(update={"design_current_ib_a": ib_a})
    return spec


def _ref_ring_vd(d_pos: list[float], total_l: float, ib_a: float) -> tuple[float, float]:
    n = len(d_pos)
    i_each = ib_a / float(n)
    i_leg_a = sum(i_each * ((total_l - d) / total_l) for d in d_pos)
    max_m = 0.0
    max_zs = 0.0
    for idx, di in enumerate(d_pos):
        mi = i_leg_a * di - sum(i_each * (di - d_pos[j]) for j in range(idx))
        zi = (di * (total_l - di)) / total_l
        if mi > max_m:
            max_m = mi
        if zi > max_zs:
            max_zs = zi
    elec_zs = round(max(1.0, min(total_l / 4.0, max_zs)), 2)
    denom = max(ib_a * elec_zs, 1e-6)
    vd = round(min(1.0, max(0.50, max_m / denom)), 4)
    return elec_zs, vd


def test_ring_kirchhoff_edge_cases_and_differential_parity() -> None:
    db = Point2D(x_mm=0.0, y_mm=0.0)
    # N = 0 (empty & control-only)
    r_small = RoutedCircuit(
        circuit_id="CR1", horizontal_length_m=1.0, vertical_drops_m=1.0, total_routed_length_m=2.0
    )
    m0 = compute_ring_kirchhoff_metrics(_make_ring_spec(), db, r_small, [])
    assert m0.total_material_length_m == 4.0
    assert m0.electrical_path_length_m == 1.0
    assert m0.distributed_vd_factor == 1.0
    assert m0.worst_case_node_id is None

    # ib_a == 0 -> vd_factor floor 0.50
    one_dev = [
        PlacedDevice(
            device_id="S1",
            room_id="R1",
            device_type=DeviceType.SOCKET_TWIN,
            label="S1",
            location_mm=Point2D(x_mm=5000.0, y_mm=0.0),
            mounting_height_mm=450.0,
        )
    ]
    r40 = RoutedCircuit(
        circuit_id="CR1", horizontal_length_m=36.0, vertical_drops_m=4.0, total_routed_length_m=40.3
    )
    m_zero = compute_ring_kirchhoff_metrics(_make_ring_spec(ib_a=0.0), db, r40, one_dev)
    assert m_zero.distributed_vd_factor == 0.5
    assert m_zero.worst_case_node_id == "S1"

    # N = 1 and N = 2
    m1 = compute_ring_kirchhoff_metrics(_make_ring_spec(), db, r40, one_dev)
    assert 0.50 <= m1.distributed_vd_factor <= 1.00
    two_devs = [
        *one_dev,
        PlacedDevice(
            device_id="S2",
            room_id="R1",
            device_type=DeviceType.SOCKET_TWIN,
            label="S2",
            location_mm=Point2D(x_mm=5000.0, y_mm=5000.0),
            mounting_height_mm=450.0,
        ),
    ]
    m2 = compute_ring_kirchhoff_metrics(_make_ring_spec(), db, r40, two_devs)
    assert 0.50 <= m2.distributed_vd_factor <= 1.00

    # N = 500 identical clamped positions (triggers 0.02*L / 0.98*L clamping with 40.3 non-dyadic L)
    clamped_devs = [
        PlacedDevice(
            device_id=f"S{i}",
            room_id="R1",
            device_type=DeviceType.SOCKET_TWIN,
            label=f"S{i}",
            location_mm=Point2D(x_mm=1000.0, y_mm=0.0),
            mounting_height_mm=450.0,
        )
        for i in range(500)
    ]
    m_clamped = compute_ring_kirchhoff_metrics(_make_ring_spec(), db, r40, clamped_devs)
    assert 0.50 <= m_clamped.distributed_vd_factor <= 1.00

    # Differential check vs O(N^2) reference over 200 random rings
    rng = random.Random(2026)
    for trial in range(200):
        n = rng.choice([1, 2, 3, 5, 11, 25, 60])
        total_l = rng.uniform(4.0, 120.0)
        ib = rng.choice([0.0, 10.0, 16.0, 20.0, 32.0])
        devs = [
            PlacedDevice(
                device_id=f"D{k}",
                room_id="R1",
                device_type=DeviceType.SOCKET_TWIN,
                label=f"D{k}",
                location_mm=Point2D(
                    x_mm=rng.uniform(-5000.0, 25000.0),
                    y_mm=rng.uniform(-5000.0, 25000.0),
                ),
                mounting_height_mm=450.0,
            )
            for k in range(n)
        ]
        route = RoutedCircuit(
            circuit_id="CR1",
            horizontal_length_m=total_l,
            vertical_drops_m=0.0,
            total_routed_length_m=total_l,
        )
        got = compute_ring_kirchhoff_metrics(_make_ring_spec(ib_a=ib), db, route, devs)
        # Recompute exact d_pos to compare against O(N^2) reference
        rem = list(devs)
        cur = _pt_key(db)
        cum: list[float] = []
        acc = 0.0
        while rem:
            nxt = min(rem, key=lambda d: _dist_m(cur, _pt_key(d.location_mm)))
            acc += max(0.4, _dist_m(cur, _pt_key(nxt.location_mm)))
            cum.append(acc)
            cur = _pt_key(nxt.location_mm)
            rem.remove(nxt)
        raw_loop = acc + max(0.4, _dist_m(cur, _pt_key(db)))
        scale = total_l / max(raw_loop, 1e-6)
        d_pos = [min(total_l * 0.98, max(total_l * 0.02, c * scale)) for c in cum]
        exp_zs, exp_vd = _ref_ring_vd(d_pos, total_l, ib)
        assert got.electrical_path_length_m == exp_zs, f"trial {trial}"
        assert got.distributed_vd_factor == exp_vd, f"trial {trial}"


# ---------------------------------------------------------------------------
# Iteration 2 regression tests (D1–D9 + vector PDF S0 path caching)
# ---------------------------------------------------------------------------


def test_s6_rotation_raw_device_id_control_chars_surrogates_and_cp1253() -> None:
    """D1: S6 rotation replay matches raw pre-sanitization device_ids in both directions."""
    clear_session_caches()
    bldg = build_cyprus_3bed_model()
    room0 = bldg.rooms[0]
    centroid = room0.centroid_mm()

    # Common clean case leaves S5Checkpoint.raw_device_ids as None (zero overhead).
    run_phase2_pipeline(bldg, use_cache=True)
    clean_ckpts = list(session_cache_mod.S5_CACHE._data.values())
    assert clean_ckpts and clean_ckpts[-1].raw_device_ids is None

    cases: list[tuple[str, str, bool]] = [
        ("DEV_\x00_1", "DEV__1", True),
        ("DEV_\x07A", "DEV_A", True),
        ("DEV_\ud800A", "DEV_A", False),
        ("DEV_\ud800\udc00_1", "DEV_\U00010000_1", False),
        ("DEV_\udcc1\udcc2\udcc3", "DEV_ΑΒΓ", False),
    ]
    for raw_id, clean_id, pydantic_valid in cases:
        if pydantic_valid:
            cdev = CustomDeviceSpec(
                device_id=raw_id,
                device_type="socket_twin",
                room_id=room0.id,
                x_mm=centroid.x_mm,
                y_mm=centroid.y_mm,
            )
        else:
            cdev = CustomDeviceSpec(
                device_id="TMP_ID",
                device_type="socket_twin",
                room_id=room0.id,
                x_mm=centroid.x_mm,
                y_mm=centroid.y_mm,
            ).model_copy(update={"device_id": raw_id})

        clear_session_caches()
        # Both directions: raw key MUST rotate; pre-sanitized key MUST NOT rotate.
        for rot_key, expect_rotated in ((raw_id, True), (clean_id, False)):
            ov = DesignOverrides(
                custom_devices=[cdev],
                device_rotation_overrides_deg={rot_key: 123.4},
            )
            cold = run_phase2_pipeline(bldg, overrides=ov, use_cache=False)
            inc1 = run_phase2_pipeline(bldg, overrides=ov, use_cache=True)
            inc2 = run_phase2_pipeline(bldg, overrides=ov, use_cache=True)

            assert inc1.spatial.devices[-1].device_id == clean_id
            assert inc1.spatial.devices[-1].rotation_is_manual is expect_rotated
            assert (inc1.spatial.devices[-1].wall_angle_deg == 123.4) is expect_rotated
            has_rot_flag = any(
                f.code == "DEVICE_ROTATED_BY_ENGINEER" for f in inc1.spatial.flags
            )
            assert has_rot_flag is expect_rotated
            _assert_equal_with_nan(_dump_normalized(inc1), _dump_normalized(cold))
            _assert_equal_with_nan(_dump_normalized(inc2), _dump_normalized(cold))

    # > 8 rotated devices containing control chars & surrogates (exact ellipsis flag parity)
    clear_session_caches()
    many_specs = [
        CustomDeviceSpec(
            device_id=f"ROT_{i}",
            device_type="socket_twin",
            room_id=room0.id,
            x_mm=centroid.x_mm,
            y_mm=centroid.y_mm,
        ).model_copy(
            update={
                "device_id": (
                    f"ROT_\x07{i}"
                    if i % 3 == 0
                    else (f"ROT_\ud800{i}" if i % 3 == 1 else f"ROT_\udcc1{i}")
                )
            }
        )
        for i in range(10)
    ]
    rot_map = {s.device_id: float((i * 37) % 360) for i, s in enumerate(many_specs)}
    ov_many = DesignOverrides(custom_devices=many_specs, device_rotation_overrides_deg=rot_map)
    cold_many = run_phase2_pipeline(bldg, overrides=ov_many, use_cache=False)
    inc_many_1 = run_phase2_pipeline(bldg, overrides=ov_many, use_cache=True)
    inc_many_2 = run_phase2_pipeline(bldg, overrides=ov_many, use_cache=True)
    _assert_equal_with_nan(_dump_normalized(inc_many_1), _dump_normalized(cold_many))
    _assert_equal_with_nan(_dump_normalized(inc_many_2), _dump_normalized(cold_many))
    rot_flags = [f for f in inc_many_2.spatial.flags if f.code == "DEVICE_ROTATED_BY_ENGINEER"]
    assert len(rot_flags) == 1 and "…" in rot_flags[0].message


def test_dwg_disk_cache_corruption_partial_copy_env_toggle_and_helpers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D2: DwgDiskCache catches truncation/append/overwrite, unlinks partial dest, & bounds dir."""
    dwg = tmp_path / "plan.dwg"
    dwg.write_bytes(b"dwg-payload-bytes")
    payload = b"0\nSECTION\n2\nENTITIES\n" + b"X" * 500 + b"\n0\nENDSEC\n0\nEOF\n"
    assert len(payload) == 537
    calls: list[Path] = []
    conv = _make_fake_converter(payload, calls=calls)

    cdir = tmp_path / "cache"
    cache = DwgDiskCache(cache_dir=cdir, max_entries=4, max_total_bytes=10_000)
    out0, _ = cache.get_or_convert(dwg, tmp_path / "o0", convert_fn=conv, converter_key="k")
    assert out0.read_bytes() == payload and len(calls) == 1

    # Non-zero partial truncation (537 -> 12 B), even with preserved mtime_ns.
    cached_file = next(cdir.glob("*.dxf"))
    orig_st = cached_file.stat()
    cached_file.write_bytes(payload[:12])
    os.utime(cached_file, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
    out_trunc, _ = cache.get_or_convert(dwg, tmp_path / "o1", convert_fn=conv, converter_key="k")
    assert out_trunc.read_bytes() == payload and len(calls) == 2

    # Appended trailing garbage (537 -> 544 B).
    cached_file = next(cdir.glob("*.dxf"))
    cached_file.write_bytes(payload + b"GARBAGE")
    out_grow, _ = cache.get_or_convert(dwg, tmp_path / "o2", convert_fn=conv, converter_key="k")
    assert out_grow.read_bytes() == payload and len(calls) == 3

    # Same-size replacement with new inode & mtime_ns is rejected and re-converted.
    cached_file = next(cdir.glob("*.dxf"))
    alt = cdir / ".swap_tmp"
    alt.write_bytes(b"Z" * len(payload))
    os.replace(alt, cached_file)
    out_swap, _ = cache.get_or_convert(dwg, tmp_path / "o3", convert_fn=conv, converter_key="k")
    assert out_swap.read_bytes() == payload and len(calls) == 4

    # Partial copy OSError MUST unlink dest before calling fallback convert_fn.
    orig_copy = shutil.copyfileobj
    saw_partial_dest: list[bool] = []
    injected = {"done": False}

    def _failing_copy(fsrc: Any, fdst: Any, length: int = 0) -> None:
        if not injected["done"] and str(getattr(fdst, "name", "")).endswith("plan.dxf"):
            injected["done"] = True
            fdst.write(b"PARTIAL")
            fdst.flush()
            raise OSError("simulated ENOSPC")
        orig_copy(fsrc, fdst, length)

    def _spy_conv(p: Path, od: Path, *, timeout_s: float = 60.0) -> tuple[Path, ReviewFlag]:
        _ = timeout_s
        saw_partial_dest.append((od / "plan.dxf").exists())
        return conv(p, od)

    monkeypatch.setattr(shutil, "copyfileobj", _failing_copy)
    out_fb, _ = cache.get_or_convert(dwg, tmp_path / "o4", convert_fn=_spy_conv, converter_key="k")
    monkeypatch.setattr(shutil, "copyfileobj", orig_copy)
    assert saw_partial_dest == [False]
    assert out_fb.read_bytes() == payload

    # Post-copy growth exceeding max_total_bytes does NOT evict valid tracked entries.
    def _growing_copy(fsrc: Any, fdst: Any, length: int = 0) -> None:
        _ = fsrc, length
        fdst.write(b"Y" * 10_050)

    dwg_big = tmp_path / "big.dwg"
    dwg_big.write_bytes(b"big-dwg-bytes")
    before_entries = cache.stats()["entries"]
    monkeypatch.setattr(shutil, "copyfileobj", _growing_copy)
    cache.get_or_convert(dwg_big, tmp_path / "o_big", convert_fn=conv, converter_key="k")
    monkeypatch.setattr(shutil, "copyfileobj", orig_copy)
    assert cache.stats()["entries"] == before_entries
    assert list(cdir.glob(".tmp_*")) == []

    # Default converter_key avoids GC id() reuse collisions & hits on same live callable.
    live_calls: list[Path] = []
    live_fn = _make_fake_converter(payload, calls=live_calls)
    cache.get_or_convert(dwg, tmp_path / "ol1", convert_fn=live_fn)
    cache.get_or_convert(dwg, tmp_path / "ol2", convert_fn=live_fn)
    assert len(live_calls) == 1
    seen_tokens: set[str] = set()
    for _ in range(5):
        ephemeral = _make_fake_converter(payload)
        tok = session_cache_mod._default_converter_key(ephemeral)
        assert tok not in seen_tokens
        seen_tokens.add(tok)
        del ephemeral
        gc.collect()

    # Pre-existing untracked *.dxf files in persistent dir are bounded by max_total_bytes.
    pdir = tmp_path / "persistent"
    pdir.mkdir()
    stale_old = pdir / "stale_old.dxf"
    stale_new = pdir / "stale_new.dxf"
    active_tmp = pdir / ".tmp_active.dxf"
    stale_old.write_bytes(b"A" * 5_000)
    stale_new.write_bytes(b"B" * 4_000)
    active_tmp.write_bytes(b"T" * 1_000)
    os.utime(stale_old, ns=(1_000_000, 1_000_000))
    os.utime(stale_new, ns=(2_000_000, 2_000_000))
    ext_target = tmp_path / "ext_keep.dxf"
    ext_target.write_bytes(b"S" * 8_000)
    link_dxf = pdir / "keep_link.dxf"
    link_dxf.symlink_to(ext_target)

    big_payload = b"0\nEOF\n" + b"M" * 5_494  # 5,500 B -> 5500 + 4000 = 9500 <= 10000
    pcache = DwgDiskCache(cache_dir=pdir, max_entries=4, max_total_bytes=10_000)
    pcache.get_or_convert(
        dwg, tmp_path / "op1", convert_fn=_make_fake_converter(big_payload), converter_key="pk"
    )
    assert not stale_old.exists()
    assert stale_new.exists()
    assert active_tmp.exists()
    assert link_dxf.is_symlink() and ext_target.exists()
    reg_dxf_bytes = sum(
        p.stat().st_size
        for p in pdir.iterdir()
        if (
            not p.is_symlink()
            and p.is_file()
            and p.suffix.lower() == ".dxf"
            and not p.name.startswith(".tmp_")
        )
    )
    assert reg_dxf_bytes <= 10_000

    # CYELEC_DWG_CACHE_DIR toggle None -> custom -> None reuses default instance without duplicates.
    monkeypatch.delenv("CYELEC_DWG_CACHE_DIR", raising=False)
    c1 = session_cache_mod._get_global_dwg_cache()
    owned_count_1 = len(session_cache_mod._OWNED_DWG_DIRS)
    monkeypatch.setenv("CYELEC_DWG_CACHE_DIR", str(tmp_path / "custom_env_dir"))
    c2 = session_cache_mod._get_global_dwg_cache()
    assert c2 is not c1
    monkeypatch.delenv("CYELEC_DWG_CACHE_DIR", raising=False)
    c3 = session_cache_mod._get_global_dwg_cache()
    assert c1 is c3
    assert isinstance(session_cache_mod._OWNED_DWG_DIRS, set)
    assert len(session_cache_mod._OWNED_DWG_DIRS) == owned_count_1

    # Case-insensitive _extract_ver_suffix preserves original suffix case.
    assert session_cache_mod._extract_ver_suffix(
        Path("UPPER_PLAN.dwg"), Path("upper_plan_r2013.dxf")
    ) == ("_r2013", ".dxf")
    assert session_cache_mod._extract_ver_suffix(
        Path("UPPER_PLAN.dwg"), Path("upper_plan_R2013.DXF")
    ) == ("_R2013", ".DXF")

    # Boundary-aware unquoted _rewrite_dwg_flag_name never corrupts substrings like "AutoCAD".
    unquoted = ReviewFlag(
        code="DWG_CONVERTED_VIA_SUBPROCESS",
        severity=ReviewSeverity.INFO,
        category="geometry",
        message="AutoCAD converted to successfully",
    )
    rewritten = session_cache_mod._rewrite_dwg_flag_name(unquoted, "to", "new.dwg")
    assert rewritten.message == "AutoCAD converted new.dwg successfully"
    no_hit = ReviewFlag(
        code="DWG_CONVERTED_VIA_SUBPROCESS",
        severity=ReviewSeverity.INFO,
        category="geometry",
        message="AutoCAD converter ok",
    )
    assert session_cache_mod._rewrite_dwg_flag_name(no_hit, "to", "new.dwg").message == (
        "AutoCAD converter ok"
    )


def test_subclass_declared_fields_fail_safe_to_s1_and_strip_preserves_unknown_meta() -> None:
    """D3: Subclass declared fields route to S1 and unknown EacProjectMetadata survives strip."""

    class SubOv(DesignOverrides):
        extra_knob: str = "a"

    class SubMeta(EacProjectMetadata):
        extra_meta: str = "x"

    class ExtraMeta(EacProjectMetadata):
        model_config = ConfigDict(extra="allow")

    bldg = build_cyprus_3bed_model()
    std = load_standards(None)

    assert classify_dirty_stage(SubOv(extra_knob="a"), SubOv(extra_knob="b")) == "S1"
    assert classify_dirty_stage(None, SubOv(extra_knob="a")) == "S1"
    assert classify_dirty_stage(DesignOverrides(), SubOv(extra_knob="a")) == "S1"
    assert classify_dirty_stage(SubOv(extra_knob="a"), SubOv(extra_knob="a")) == "NONE"
    assert (
        build_stage_keys(bldg, SubOv(extra_knob="a"), std, None).s1_key
        != build_stage_keys(bldg, SubOv(extra_knob="b"), std, None).s1_key
    )

    ov_mx = DesignOverrides(eac_metadata=SubMeta(extra_meta="x"))
    ov_my = DesignOverrides(eac_metadata=SubMeta(extra_meta="y"))
    assert classify_dirty_stage(ov_mx, ov_my) == "S1"
    assert classify_dirty_stage(None, ov_mx) == "S1"
    assert classify_dirty_stage(DesignOverrides(eac_metadata=EacProjectMetadata()), ov_mx) == "S1"
    assert (
        build_stage_keys(bldg, ov_mx, std, None).s1_key
        != build_stage_keys(bldg, ov_my, std, None).s1_key
    )

    # _strip_s6_fields_for_cache blanks all 21 PII fields while retaining unknown/extra fields.
    default_meta = EacProjectMetadata()
    pii_sub = SubMeta(
        supply_connection_type="overhead",
        owner_name="TOP_SECRET_OWNER",
        district="Nicosia",
        contractor_name="SECRET_CONTRACTOR",
        eac_premises_no="999999",
        extra_meta="keep_me_s4",
    )
    stripped_ov = pipeline_mod._strip_s6_fields_for_cache(DesignOverrides(eac_metadata=pii_sub))
    assert stripped_ov is not None and isinstance(stripped_ov.eac_metadata, SubMeta)
    assert stripped_ov.eac_metadata.supply_connection_type == "overhead"
    assert stripped_ov.eac_metadata.extra_meta == "keep_me_s4"
    for field_name in S6_EAC_METADATA_FIELDS:
        assert getattr(stripped_ov.eac_metadata, field_name) == getattr(default_meta, field_name)

    extra_meta_obj = ExtraMeta.model_validate(
        {"owner_name": "SECRET_EXTRA", "future_s4_flag": "enabled"}
    )
    stripped_extra = pipeline_mod._strip_s6_fields_for_cache(
        DesignOverrides(eac_metadata=extra_meta_obj)
    )
    assert stripped_extra is not None and stripped_extra.eac_metadata is not None
    assert stripped_extra.eac_metadata.owner_name == default_meta.owner_name
    assert stripped_extra.eac_metadata.model_extra == {"future_s4_flag": "enabled"}


def test_standards_and_vendor_selectivity_live_mutation_fingerprints(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D4: In-place StandardsBundle mutation & same-mtime YAML edits immediately miss caches."""
    src_std = resolve_standards_dir(None)
    tmp_std = tmp_path / "standards"
    shutil.copytree(src_std, tmp_std)

    bldg = build_cyprus_3bed_model()
    try:
        clear_session_caches()
        clear_standards_cache()
        std = load_standards(tmp_std)
        fp0 = standards_fingerprint(std, tmp_std)
        r0 = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)

        # In-place vat_rate mutation invalidates S5 immediately without clearing caches.
        std.boq_rates.vat_rate = 0.25
        fp1 = standards_fingerprint(std, tmp_std)
        assert fp1 != fp0
        r_cached = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        r_cold = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=False)
        assert r_cached.design.boq.grand_total_eur != r0.design.boq.grand_total_eur
        assert r_cached.design.boq.grand_total_eur == r_cold.design.boq.grand_total_eur

        # In-place u0_v mutation invalidates fingerprint immediately.
        std.eac_rules.system_nominal.u0_v = 240.0
        fp2 = standards_fingerprint(std, tmp_std)
        assert fp2 != fp1

        # Non-finite floats & lone UTF-16 surrogates in mutated StandardsBundle stay distinct.
        edge_fps: set[str] = set()
        for val in (0.0, -0.0, float("nan"), -float("nan"), float("inf"), float("-inf")):
            s_copy = std.model_copy(deep=True)
            s_copy.boq_rates.vat_rate = val
            edge_fps.add(standards_fingerprint(s_copy, tmp_std))
        s_surr = std.model_copy(deep=True)
        s_surr.boq_rates.currency = "EUR\ud800"
        edge_fps.add(standards_fingerprint(s_surr, tmp_std))
        assert len(edge_fps) == 7

        # Same-size, same-mtime_ns edit to vendor_selectivity.yaml changes fingerprint immediately.
        monkeypatch.setenv("CYELEC_STANDARDS_DIR", str(tmp_std))
        vsel = tmp_std / "vendor_selectivity.yaml"
        orig_bytes = vsel.read_bytes()
        orig_st = vsel.stat()
        fp_vs0 = vendor_selectivity_fingerprint()
        flipped = (b"#" if orig_bytes[:1] != b"#" else b" ") + orig_bytes[1:]
        assert len(flipped) == len(orig_bytes)
        vsel.write_bytes(flipped)
        os.utime(vsel, ns=(orig_st.st_atime_ns, orig_st.st_mtime_ns))
        assert vsel.stat().st_mtime_ns == orig_st.st_mtime_ns
        assert vsel.stat().st_size == orig_st.st_size
        fp_vs1 = vendor_selectivity_fingerprint()
        assert fp_vs1 != fp_vs0
    finally:
        clear_standards_cache()
        clear_session_caches()


def test_deep_clone_and_pipeline_preserve_pydantic_fields_set() -> None:
    """D5: deep_clone & ephemeral building strip/restore preserve model_dump(exclude_unset=True)."""
    assert deep_clone(DesignOverrides()).model_fields_set == set()
    ov_hi = DesignOverrides(notes="hi")
    assert deep_clone(ov_hi).model_dump(exclude_unset=True) == {"notes": "hi"}

    clear_session_caches()
    for tmpl in (BenchmarkTemplate.APARTMENT_3BED, BenchmarkTemplate.VILLA_2STOREY):
        bldg = generate_benchmark_dxf(tmpl)
        for ov in (
            None,
            DesignOverrides(ambient_temp_c=50),
            DesignOverrides(notes="note", eac_metadata=EacProjectMetadata(owner_name="Alice")),
        ):
            cold = run_phase2_pipeline(bldg, overrides=ov, use_cache=False).model_dump(
                exclude_unset=True
            )
            inc1 = run_phase2_pipeline(bldg, overrides=ov, use_cache=True).model_dump(
                exclude_unset=True
            )
            inc2 = run_phase2_pipeline(bldg, overrides=ov, use_cache=True).model_dump(
                exclude_unset=True
            )
            cold["design"]["provenance"]["timestamp_utc"] = "NORM"
            inc1["design"]["provenance"]["timestamp_utc"] = "NORM"
            inc2["design"]["provenance"]["timestamp_utc"] = "NORM"
            assert inc1 == cold
            assert inc2 == cold

    # Switching between source_file explicitly set vs unset restores caller's fields_set.
    b_unset = build_cyprus_3bed_model()
    assert "source_file" not in b_unset.model_fields_set
    b_set = b_unset.model_copy(update={"source_file": "/tmp/example.dxf"})
    r_set = run_phase2_pipeline(b_set, use_cache=True)
    r_unset = run_phase2_pipeline(b_unset, use_cache=True)
    assert "source_file" in r_set.design.building.model_fields_set
    assert "source_file" not in r_unset.design.building.model_fields_set


def test_nearest_graph_node_incomplete_or_duplicate_node_order_fallback() -> None:
    """D7: Incomplete or duplicate node_order falls back to exact graph insertion order."""
    g_missing = nx.Graph()
    g_missing.add_nodes_from([(0, 0), (10, 0)])
    assert (
        _nearest_graph_node(
            g_missing,
            Point2D(x_mm=5.0, y_mm=0.0),
            all_on_10mm_grid=True,
            node_order={(10, 0): 1},
        )
        == (0, 0)
    )

    g_dup2 = nx.Graph()
    g_dup2.add_nodes_from([(10, 0), (0, 0)])
    assert (
        _nearest_graph_node(
            g_dup2,
            Point2D(x_mm=5.0, y_mm=0.0),
            all_on_10mm_grid=True,
            node_order={(10, 0): 0, (0, 0): 0},
        )
        == (10, 0)
    )

    g_dup4 = nx.Graph()
    g_dup4.add_nodes_from([(10, 10), (0, 0), (10, 0), (0, 10)])
    assert (
        _nearest_graph_node(
            g_dup4,
            Point2D(x_mm=5.0, y_mm=5.0),
            all_on_10mm_grid=True,
            node_order={(10, 10): 1, (0, 0): 1, (10, 0): 2, (0, 10): 3},
        )
        == (10, 10)
    )

    # Ghost key absent from graph does not break valid lookup.
    g_ghost = nx.Graph()
    g_ghost.add_nodes_from([(10, 0)])
    assert (
        _nearest_graph_node(
            g_ghost,
            Point2D(x_mm=5.0, y_mm=0.0),
            all_on_10mm_grid=True,
            node_order={(0, 0): 0, (10, 0): 1},
        )
        == (10, 0)
    )


def test_unvalidated_out_of_range_ambient_temp_parity() -> None:
    """D8: Unvalidated ambient_temp_c outside [10, 70] raises ValidationError identically."""
    bldg = build_cyprus_3bed_model()
    for bad_amb in (0, 5, 71, 99):
        clear_session_caches()
        ov = DesignOverrides().model_copy(update={"ambient_temp_c": bad_amb})
        with pytest.raises(ValidationError):
            run_phase2_pipeline(bldg, overrides=ov, use_cache=False)
        with pytest.raises(ValidationError):
            run_phase2_pipeline(bldg, overrides=ov, use_cache=True)


def test_canonical_sha256_iter2_edge_cases_and_inner_ingest_dxf_bypass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """D9: NaN bits, bytes/bytearray/memoryview, Mapping subclasses, huge int, inner ingest_dxf."""
    pos_nan = float("nan")
    neg_nan = -float("nan")
    payload_nan = struct.unpack("!d", bytes.fromhex("7ff8000000000001"))[0]
    nan_digests = {
        canonical_sha256(pos_nan),
        canonical_sha256(neg_nan),
        canonical_sha256(payload_nan),
    }
    assert len(nan_digests) == 3

    # Distinct NaN sign bit is preserved end-to-end across S4 cache lookup (ze_or_ra_ohm).
    clear_session_caches()
    bldg = build_cyprus_3bed_model()
    ov_pos_nan = DesignOverrides().model_copy(update={"ze_or_ra_ohm": pos_nan})
    ov_neg_nan = DesignOverrides().model_copy(update={"ze_or_ra_ohm": neg_nan})
    run_phase2_pipeline(bldg, overrides=ov_pos_nan, use_cache=True)
    res_neg_cached = run_phase2_pipeline(bldg, overrides=ov_neg_nan, use_cache=True)
    res_neg_cold = run_phase2_pipeline(bldg, overrides=ov_neg_nan, use_cache=False)
    assert struct.pack("!d", res_neg_cached.design.ze_or_ra_ohm) == struct.pack(
        "!d", res_neg_cold.design.ze_or_ra_ohm
    )

    # Distinct tags for bytes, bytearray, memoryview.
    assert (
        len(
            {
                canonical_sha256(b"abc"),
                canonical_sha256(bytearray(b"abc")),
                canonical_sha256(memoryview(b"abc")),
            }
        )
        == 3
    )

    # Order-invariant MappingProxyType and dict subclasses, distinct from plain dict.
    class SubDict(dict[str, int]):
        pass

    mp1 = MappingProxyType({"a": 1, "b": 2})
    mp2 = MappingProxyType({"b": 2, "a": 1})
    sd1 = SubDict({"a": 1, "b": 2})
    sd2 = SubDict({"b": 2, "a": 1})
    plain = {"a": 1, "b": 2}
    assert canonical_sha256(mp1) == canonical_sha256(mp2)
    assert canonical_sha256(sd1) == canonical_sha256(sd2)
    assert len({canonical_sha256(mp1), canonical_sha256(sd1), canonical_sha256(plain)}) == 3

    # Huge integers (> 4,300 decimal digits) hash cleanly without ValueError.
    huge = 10**5000
    assert len({canonical_sha256(huge), canonical_sha256(huge + 1), canonical_sha256(-huge)}) == 3

    # Inner cyelec.ingest.dxf_ingest.ingest_dxf monkeypatch bypasses S0_MULTIFLOOR_CACHE.
    clear_session_caches()
    dxf_path = tmp_path / "gf.dxf"
    generate_cyprus_3bed_dxf(dxf_path)
    blob = dxf_path.read_bytes()
    orig_ingest = dxf_ingest.ingest_dxf
    spy_calls = 0

    def _spy_ingest(*args: Any, **kwargs: Any) -> Any:
        nonlocal spy_calls
        spy_calls += 1
        return orig_ingest(*args, **kwargs)

    # Warm once unpatched, then patch inner dxf_ingest.ingest_dxf.
    api_workers.solve_multifloor_dxf_sync([("GF", blob, ".dxf")], None, None, None)
    monkeypatch.setattr(dxf_ingest, "ingest_dxf", _spy_ingest)
    api_workers.solve_multifloor_dxf_sync([("GF", blob, ".dxf")], None, None, None)
    api_workers.solve_multifloor_dxf_sync([("GF", blob, ".dxf")], None, None, None)
    assert spy_calls == 2


def _write_synthetic_vector_plan_pdf(out_pdf: Path, *, extra_label: str = "") -> None:
    """Write a minimal zero-dependency PDF 1.4 architectural vector plan (scale 1:100)."""
    cmds: list[str] = ["0 0 0 RG", "1.0 w"]

    def _rect(x0: float, y0: float, x1: float, y1: float, w: float) -> None:
        cmds.extend(
            [
                f"{w:.2f} w",
                f"{x0:.1f} {y0:.1f} m {x1:.1f} {y0:.1f} l S",
                f"{x1:.1f} {y0:.1f} m {x1:.1f} {y1:.1f} l S",
                f"{x1:.1f} {y1:.1f} m {x0:.1f} {y1:.1f} l S",
                f"{x0:.1f} {y1:.1f} m {x0:.1f} {y0:.1f} l S",
            ]
        )

    _rect(100, 450, 380, 690, 1.0)
    _rect(106, 456, 374, 684, 0.9)
    _rect(106, 456, 250, 684, 0.7)
    _rect(253, 570, 374, 684, 0.7)
    _rect(253, 456, 374, 567, 0.7)
    for k in range(5):
        y_t = 470 + k * 45
        cmds.append(f"0.60 w 250.0 {y_t:.1f} m 253.0 {y_t:.1f} l S")
        cmds.append(f"0.60 w 100.0 {y_t:.1f} m 106.0 {y_t:.1f} l S")
        cmds.append(f"0.60 w 374.0 {y_t:.1f} m 380.0 {y_t:.1f} l S")
    cmds.extend(
        [
            "BT /F1 10 Tf 155 590 Td (Kitchen) Tj ET",
            "BT /F1 10 Tf 155 540 Td (Living Room) Tj ET",
            "BT /F1 10 Tf 285 625 Td (Bedroom 1) Tj ET",
            "BT /F1 10 Tf 285 510 Td (Bathroom) Tj ET",
            f"BT /F1 11 Tf 110 410 Td (FLOOR PLAN SCALE 1:100 {extra_label}) Tj ET",
        ]
    )
    stream_bytes = "\n".join(cmds).encode("latin-1")
    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n"
        ),
        (
            b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>\nendobj\n"
        ),
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream\nendobj\n"
        ),
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "latin-1"
        )
    )
    out_pdf.write_bytes(bytes(buf))


def test_s0_vector_pdf_path_ingest_cache_hit_and_miss(tmp_path: Path) -> None:
    """Vector .pdf Path ingest caches in S0_FILE_CACHE, restores live path, & misses on edit."""
    clear_session_caches()
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    pdf_a = dir_a / "house_plan.pdf"
    pdf_b = dir_b / "house_plan.pdf"
    _write_synthetic_vector_plan_pdf(pdf_a)
    pdf_b.write_bytes(pdf_a.read_bytes())

    res_a = run_phase2_pipeline(pdf_a, use_cache=True)
    st1 = get_session_cache_stats()["s0_file"]
    assert st1["misses"] == 1 and st1["hits"] == 0
    assert res_a.design.building.source_file == str(pdf_a)

    # Identical bytes in a second directory hit S0 and restore live source_file + exact parity.
    res_b = run_phase2_pipeline(pdf_b, use_cache=True)
    cold_b = run_phase2_pipeline(pdf_b, use_cache=False)
    st2 = get_session_cache_stats()["s0_file"]
    assert st2["hits"] == 1 and st2["misses"] == 1
    assert res_b.design.building.source_file == str(pdf_b)
    _assert_equal_with_nan(_dump_normalized(res_b), _dump_normalized(cold_b))

    # Modified PDF bytes trigger an S0 miss.
    _write_synthetic_vector_plan_pdf(pdf_b, extra_label="REV2")
    run_phase2_pipeline(pdf_b, use_cache=True)
    st3 = get_session_cache_stats()["s0_file"]
    assert st3["misses"] == 2 and st3["entries"] == 2


def test_default_converter_key_bound_methods_classmethods_and_pruning(tmp_path: Path) -> None:
    """I2-F1: Bound methods & @classmethods hit stably with 1 prunable _CONV_KEY_REFS entry."""
    payload = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n" * 4

    class Svc:
        cls_calls = 0

        def __init__(self, tag: str) -> None:
            self.tag = tag
            self.calls = 0

        def convert(
            self, p: Path, od: Path, *, timeout_s: float = 60.0
        ) -> tuple[Path, ReviewFlag]:
            _ = timeout_s
            self.calls += 1
            od.mkdir(parents=True, exist_ok=True)
            out = od / f"{p.stem}.dxf"
            out.write_bytes(payload)
            return out, ReviewFlag(
                code="DWG_CONVERTED_VIA_SUBPROCESS",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=f"Converted '{p.name}' ({self.tag})",
            )

        @classmethod
        def cls_convert(
            cls, p: Path, od: Path, *, timeout_s: float = 60.0
        ) -> tuple[Path, ReviewFlag]:
            _ = timeout_s
            cls.cls_calls += 1
            od.mkdir(parents=True, exist_ok=True)
            out = od / f"{p.stem}.dxf"
            out.write_bytes(payload)
            return out, ReviewFlag(
                code="DWG_CONVERTED_VIA_SUBPROCESS",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=f"Converted '{p.name}' ({cls.__name__})",
            )

    class Sub(Svc):
        cls_calls = 0

    class SlottedSvc:
        __slots__ = ()

        def convert(
            self, p: Path, od: Path, *, timeout_s: float = 60.0
        ) -> tuple[Path, ReviewFlag]:
            _ = timeout_s
            od.mkdir(parents=True, exist_ok=True)
            out = od / f"{p.stem}.dxf"
            out.write_bytes(payload)
            return out, ReviewFlag(
                code="DWG_CONVERTED_VIA_SUBPROCESS",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=f"Converted '{p.name}'",
            )

    svc1 = Svc("one")
    svc2 = Svc("two")
    stored_m = svc1.convert
    tok_stored_1 = session_cache_mod._default_converter_key(stored_m)
    tok_stored_2 = session_cache_mod._default_converter_key(stored_m)
    tok_fresh = session_cache_mod._default_converter_key(svc1.convert)
    assert tok_stored_1 == tok_stored_2 == tok_fresh
    assert session_cache_mod._default_converter_key(svc2.convert) != tok_stored_1

    tok_cls_1 = session_cache_mod._default_converter_key(Svc.cls_convert)
    tok_cls_2 = session_cache_mod._default_converter_key(Svc.cls_convert)
    tok_sub_1 = session_cache_mod._default_converter_key(Sub.cls_convert)
    tok_sub_2 = session_cache_mod._default_converter_key(Sub.cls_convert)
    assert tok_cls_1 == tok_cls_2
    assert tok_sub_1 == tok_sub_2
    assert tok_cls_1 != tok_sub_1

    # Non-weakrefable __slots__ = () bound method returns unique fn:u* without leaking refs.
    slotted = SlottedSvc()
    refs_before_slot = len(session_cache_mod._CONV_KEY_REFS)
    s_tok1 = session_cache_mod._default_converter_key(slotted.convert)
    s_tok2 = session_cache_mod._default_converter_key(slotted.convert)
    assert s_tok1.startswith("fn:u") and s_tok2.startswith("fn:u") and s_tok1 != s_tok2
    assert len(session_cache_mod._CONV_KEY_REFS) == refs_before_slot

    # Repeated bound-method access hits cache and does NOT evict unrelated entry (max_entries=2).
    dwg_a = tmp_path / "a.dwg"
    dwg_b = tmp_path / "b.dwg"
    dwg_a.write_bytes(b"AC1032_A")
    dwg_b.write_bytes(b"AC1032_B")
    plain_calls: list[Path] = []
    plain_conv = _make_fake_converter(payload, calls=plain_calls)
    cache = DwgDiskCache(cache_dir=tmp_path / "c_meth", max_entries=2, max_total_bytes=20_000)

    cache.get_or_convert(dwg_a, tmp_path / "oa1", convert_fn=plain_conv)
    cache.get_or_convert(dwg_b, tmp_path / "ob1", convert_fn=stored_m)
    cache.get_or_convert(dwg_b, tmp_path / "ob2", convert_fn=stored_m)
    cache.get_or_convert(dwg_b, tmp_path / "ob3", convert_fn=svc1.convert)
    cache.get_or_convert(dwg_a, tmp_path / "oa2", convert_fn=plain_conv)
    st = cache.stats()
    assert svc1.calls == 1
    assert len(plain_calls) == 1
    assert st["hits"] == 3
    assert st["entries"] == 2
    assert st["evictions"] == 0

    # @classmethod hits for Svc, distinct miss for Sub.
    cls_cache = DwgDiskCache(cache_dir=tmp_path / "c_cls", max_entries=4, max_total_bytes=20_000)
    cls_cache.get_or_convert(dwg_a, tmp_path / "oc1", convert_fn=Svc.cls_convert)
    cls_cache.get_or_convert(dwg_a, tmp_path / "oc2", convert_fn=Svc.cls_convert)
    cls_cache.get_or_convert(dwg_a, tmp_path / "oc3", convert_fn=Sub.cls_convert)
    cls_cache.get_or_convert(dwg_a, tmp_path / "oc4", convert_fn=Sub.cls_convert)
    assert Svc.cls_calls == 1 and Sub.cls_calls == 1
    assert cls_cache.stats()["hits"] == 2 and cls_cache.stats()["entries"] == 2

    # 80 temporary svc.convert accesses create strictly 1 slot, pruned once receiver is GC'd.
    probe_svc = Svc("probe")
    probe_key = ("m", id(probe_svc), id(Svc.convert))
    refs_before = len(session_cache_mod._CONV_KEY_REFS)
    probe_tokens = {session_cache_mod._default_converter_key(probe_svc.convert) for _ in range(80)}
    assert len(probe_tokens) == 1
    assert probe_key in session_cache_mod._CONV_KEY_REFS
    assert len(session_cache_mod._CONV_KEY_REFS) == refs_before + 1

    del probe_svc
    gc.collect()
    # Drive pruning (threshold >= 64) with transient weakrefable lambdas.
    holders = [lambda _i=i: _i for i in range(64)]
    for fn in holders:
        session_cache_mod._default_converter_key(fn)
    assert probe_key not in session_cache_mod._CONV_KEY_REFS
    del holders
    gc.collect()


def test_dwg_disk_cache_post_open_toctou_and_same_size_mtime_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """I2-F2: Mid-copy trunc/append & same-size same-mtime overwrite are rejected without hits."""
    payload = b"0\nSECTION\n" + b"X" * 400 + b"\n0\nEOF\n"
    dwg = tmp_path / "plan.dwg"
    dwg.write_bytes(b"AC1032_TOCTOU")
    orig_copy = shutil.copyfileobj

    for mode in ("trunc_before", "append_before", "append_after", "same_size_same_mtime"):
        sub = tmp_path / mode
        cdir = sub / "cache"
        cache = DwgDiskCache(cache_dir=cdir, max_entries=4, max_total_bytes=10_000)
        calls = 0
        observed_before_fallback: list[tuple[bool, int, bool]] = []
        cached_ref: dict[str, Path] = {}

        def _conv(
            p: Path,
            od: Path,
            *,
            timeout_s: float = 60.0,
            _cache: DwgDiskCache = cache,
            _obs: list[tuple[bool, int, bool]] = observed_before_fallback,
            _cref: dict[str, Path] = cached_ref,
        ) -> tuple[Path, ReviewFlag]:
            nonlocal calls
            _ = timeout_s
            calls += 1
            if calls == 2:
                _obs.append(
                    (
                        (od / "plan.dxf").exists(),
                        _cache.stats()["entries"],
                        _cref["path"].exists(),
                    )
                )
            od.mkdir(parents=True, exist_ok=True)
            out = od / f"{p.stem}.dxf"
            out.write_bytes(payload)
            return out, ReviewFlag(
                code="DWG_CONVERTED_VIA_SUBPROCESS",
                severity=ReviewSeverity.INFO,
                category="geometry",
                message=f"Converted '{p.name}'",
            )

        out1, _ = cache.get_or_convert(dwg, sub / "o1", convert_fn=_conv, converter_key="k")
        assert out1.read_bytes() == payload and calls == 1
        cf = next(cdir.glob("*.dxf"))
        cached_ref["path"] = cf

        if mode == "same_size_same_mtime":
            st_before = cf.stat()
            with cf.open("r+b") as wf:
                wf.write(b"Z" * len(payload))
            os.utime(cf, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
            st_after = cf.stat()
            assert st_after.st_ino == st_before.st_ino
            assert st_after.st_size == st_before.st_size
            assert st_after.st_mtime_ns == st_before.st_mtime_ns
            out2, _ = cache.get_or_convert(dwg, sub / "o2", convert_fn=_conv, converter_key="k")
        else:
            triggered = {"done": False}

            def _sabotage_copy(
                fsrc: Any,
                fdst: Any,
                length: int = 0,
                _mode: str = mode,
                _cf: Path = cf,
                _trig: dict[str, bool] = triggered,
            ) -> None:
                if not _trig["done"]:
                    _trig["done"] = True
                    if _mode == "trunc_before":
                        with _cf.open("r+b") as wf:
                            wf.truncate(15)
                        orig_copy(fsrc, fdst, length)
                        return
                    if _mode == "append_before":
                        with _cf.open("ab") as wf:
                            wf.write(b"JUNK!")
                        orig_copy(fsrc, fdst, length)
                        return
                    orig_copy(fsrc, fdst, length)
                    with _cf.open("ab") as wf:
                        wf.write(b"JUNK!")
                    return
                orig_copy(fsrc, fdst, length)

            monkeypatch.setattr(shutil, "copyfileobj", _sabotage_copy)
            try:
                out2, _ = cache.get_or_convert(dwg, sub / "o2", convert_fn=_conv, converter_key="k")
            finally:
                monkeypatch.setattr(shutil, "copyfileobj", orig_copy)

        assert out2.read_bytes() == payload
        assert calls == 2
        assert observed_before_fallback == [(False, 0, False)]
        st = cache.stats()
        assert st["hits"] == 0
        assert st["misses"] == 2
        assert st["entries"] == 1
        assert st["total_bytes"] == len(payload)


def test_dwg_disk_cache_preserves_readonly_dest_on_permission_error(tmp_path: Path) -> None:
    """P-1: Failed dest.open('wb') (PermissionError on 0o444 file) must NOT unlink dest."""
    payload = b"0\nSECTION\n0\nEOF\n" * 4
    dwg = tmp_path / "plan.dwg"
    dwg.write_bytes(b"AC1032_RO")
    cache = DwgDiskCache(cache_dir=tmp_path / "cache", max_entries=4, max_total_bytes=10_000)
    base_conv = _make_fake_converter(payload)
    cache.get_or_convert(dwg, tmp_path / "o1", convert_fn=base_conv, converter_key="k")

    o2 = tmp_path / "o2"
    o2.mkdir()
    ro_dest = o2 / "plan.dxf"
    sentinel = b"KEEP-PREEXISTING-READONLY-DXF"
    ro_dest.write_bytes(sentinel)
    os.chmod(ro_dest, 0o444)

    observed: list[tuple[bool, bytes]] = []

    def _spy_conv(p: Path, od: Path, *, timeout_s: float = 60.0) -> tuple[Path, ReviewFlag]:
        _ = timeout_s
        observed.append((ro_dest.exists(), ro_dest.read_bytes() if ro_dest.exists() else b""))
        alt = od / "plan_fallback.dxf"
        alt.write_bytes(payload)
        return alt, ReviewFlag(
            code="DWG_CONVERTED_VIA_SUBPROCESS",
            severity=ReviewSeverity.INFO,
            category="geometry",
            message=f"Converted '{p.name}'",
        )

    try:
        out, _ = cache.get_or_convert(dwg, o2, convert_fn=_spy_conv, converter_key="k")
        assert out.read_bytes() == payload
        assert observed == [(True, sentinel)]
        assert ro_dest.exists() and ro_dest.read_bytes() == sentinel
        st = cache.stats()
        assert st["hits"] == 0 and st["misses"] == 2
    finally:
        if ro_dest.exists():
            os.chmod(ro_dest, 0o644)


def test_standards_fingerprint_nested_subclasses_and_nan_dict_keys() -> None:
    """P-2 & P-3: Nested StandardsBundle subclasses & float NaN dict keys stay distinct."""
    from cyelec.standards_loader import (
        CableEntry,
        CableStandards,
        CyprusBoqRates,
        StandardsBundle,
    )

    std = load_standards(None)
    base_fp = standards_fingerprint(std, None)

    # P-2: nested subclasses on boq_rates (declared field & extra="allow") and cables.cables[0].
    class SubBoqRates(CyprusBoqRates):
        custom_fee: float = 10.0

    class AllowBoqRates(CyprusBoqRates):
        model_config = ConfigDict(extra="allow")

    class SubCableEntry(CableEntry):
        extra_item_tag: str = "x"

    bdata = {f: getattr(std.boq_rates, f) for f in CyprusBoqRates.model_fields}
    sb_a = StandardsBundle(
        cables=std.cables,
        devices=std.devices,
        eac_rules=std.eac_rules,
        room_templates=std.room_templates,
        boq_rates=SubBoqRates(**bdata, custom_fee=10.0),
    )
    sb_b = StandardsBundle(
        cables=std.cables,
        devices=std.devices,
        eac_rules=std.eac_rules,
        room_templates=std.room_templates,
        boq_rates=SubBoqRates(**bdata, custom_fee=99.0),
    )
    ab_a = StandardsBundle(
        cables=std.cables,
        devices=std.devices,
        eac_rules=std.eac_rules,
        room_templates=std.room_templates,
        boq_rates=AllowBoqRates(**bdata, dyn_fee=1.0),
    )
    ab_b = StandardsBundle(
        cables=std.cables,
        devices=std.devices,
        eac_rules=std.eac_rules,
        room_templates=std.room_templates,
        boq_rates=AllowBoqRates(**bdata, dyn_fee=2.0),
    )
    first_cable = std.cables.cables[0]
    e_data = {f: getattr(first_cable, f) for f in CableEntry.model_fields}
    cdata = {f: getattr(std.cables, f) for f in CableStandards.model_fields}
    ce_x = std.model_copy(
        update={
            "cables": CableStandards(
                **{
                    **cdata,
                    "cables": [SubCableEntry(**e_data, extra_item_tag="x"), *std.cables.cables[1:]],
                }
            )
        }
    )
    ce_y = std.model_copy(
        update={
            "cables": CableStandards(
                **{
                    **cdata,
                    "cables": [SubCableEntry(**e_data, extra_item_tag="y"), *std.cables.cables[1:]],
                }
            )
        }
    )

    sub_fps = [
        base_fp,
        standards_fingerprint(sb_a, None),
        standards_fingerprint(sb_b, None),
        standards_fingerprint(ab_a, None),
        standards_fingerprint(ab_b, None),
        standards_fingerprint(ce_x, None),
        standards_fingerprint(ce_y, None),
    ]
    assert len(set(sub_fps)) == len(sub_fps)

    # P-3: distinct IEEE-754 float NaN bit patterns used as dict keys stay distinct.
    pnan = struct.unpack("!d", bytes.fromhex("7ff8000000000000"))[0]
    nnan = struct.unpack("!d", bytes.fromhex("fff8000000000000"))[0]
    qnan_1 = struct.unpack("!d", bytes.fromhex("7ff8000000000001"))[0]
    s_p = std.model_copy(
        update={"cables": CableStandards(**{**cdata, "extra_cpc_r20_mohm_per_m": {pnan: 42.0}})}
    )
    s_n = std.model_copy(
        update={"cables": CableStandards(**{**cdata, "extra_cpc_r20_mohm_per_m": {nnan: 42.0}})}
    )
    s_q = std.model_copy(
        update={"cables": CableStandards(**{**cdata, "extra_cpc_r20_mohm_per_m": {qnan_1: 42.0}})}
    )
    nan_fps = {
        standards_fingerprint(s_p, None),
        standards_fingerprint(s_n, None),
        standards_fingerprint(s_q, None),
    }
    assert len(nan_fps) == 3
    assert base_fp not in nan_fps


def test_standards_fingerprint_exact_tree_guard_blocks_type_and_subclass_collisions(
    tmp_path: Path,
) -> None:
    """I3-P2-1 / I3-F1 / I3-F2: Exact-tree guard + strict model_dump prevent J: collisions."""
    import decimal
    import hashlib

    import pydantic_core
    from pydantic import Field

    from cyelec.models.electrical import BreakerCurve
    from cyelec.standards_loader import CyprusBoqRates, StandardsBundle

    std = load_standards(None)
    resolved = str(resolve_standards_dir(None).resolve())
    assert session_cache_mod._is_exact_standards_tree(std) is True
    expected_raw = pydantic_core.to_json(
        std.model_dump(warnings="error"),
        inf_nan_mode="constants",
    )
    expected_j_fp = canonical_sha256((resolved, "J:" + hashlib.sha256(expected_raw).hexdigest()))
    base_fp = standards_fingerprint(std, None)
    assert base_fp == expected_j_fp

    # Wrong-type mutations on base StandardsBundle must all diverge (C: fallback).
    s_cg_int = std.model_copy(
        update={"cables": std.cables.model_copy(update={"cg_grouping": {99: 0.5}})}
    )
    s_cg_str = std.model_copy(
        update={"cables": std.cables.model_copy(update={"cg_grouping": {"99": 0.5}})}
    )
    s_cg_bool = std.model_copy(
        update={"cables": std.cables.model_copy(update={"cg_grouping": {True: 0.5}})}
    )
    s_cg_bool_str = std.model_copy(
        update={"cables": std.cables.model_copy(update={"cg_grouping": {"true": 0.5}})}
    )
    assert (
        len(
            {
                standards_fingerprint(s_cg_int, None),
                standards_fingerprint(s_cg_str, None),
                standards_fingerprint(s_cg_bool, None),
                standards_fingerprint(s_cg_bool_str, None),
            }
        )
        == 4
    )

    s_cpc_flt = std.model_copy(
        update={"cables": std.cables.model_copy(update={"extra_cpc_r20_mohm_per_m": {1.5: 1.0}})}
    )
    s_cpc_flt_str = std.model_copy(
        update={"cables": std.cables.model_copy(update={"extra_cpc_r20_mohm_per_m": {"1.5": 1.0}})}
    )
    s_cpc_int = std.model_copy(
        update={"cables": std.cables.model_copy(update={"extra_cpc_r20_mohm_per_m": {777: 1.0}})}
    )
    s_cpc_int_str = std.model_copy(
        update={"cables": std.cables.model_copy(update={"extra_cpc_r20_mohm_per_m": {"777": 1.0}})}
    )
    assert standards_fingerprint(s_cpc_flt, None) != standards_fingerprint(s_cpc_flt_str, None)
    assert standards_fingerprint(s_cpc_int, None) != standards_fingerprint(s_cpc_int_str, None)

    def _with_cable_map(mapping: dict[Any, float]) -> StandardsBundle:
        return std.model_copy(
            update={"boq_rates": std.boq_rates.model_copy(update={"cable_eur_per_m": mapping})}
        )

    assert standards_fingerprint(_with_cable_map({1: 5.0}), None) != standards_fingerprint(
        _with_cable_map({"1": 5.0}), None
    )
    assert standards_fingerprint(_with_cable_map({b"x": 5.0}), None) != standards_fingerprint(
        _with_cable_map({"x": 5.0}), None
    )
    assert standards_fingerprint(_with_cable_map({None: 5.0}), None) != standards_fingerprint(
        _with_cable_map({"None": 5.0}), None
    )
    assert standards_fingerprint(
        _with_cable_map({BreakerCurve.B: 5.0}), None
    ) != standards_fingerprint(_with_cable_map({"B": 5.0}), None)

    # Literal-keyed outer dict & Literal scalar slots (where pydantic_core omits warnings).
    s_ca_outer_int = std.model_copy(
        update={"cables": std.cables.model_copy(update={"ca_ambient": {1: {30: 1.0}}})}
    )
    s_ca_outer_str = std.model_copy(
        update={"cables": std.cables.model_copy(update={"ca_ambient": {"1": {30: 1.0}}})}
    )
    assert standards_fingerprint(s_ca_outer_int, None) != standards_fingerprint(
        s_ca_outer_str, None
    )
    s_lit_int = std.model_copy(
        update={
            "eac_rules": std.eac_rules.model_copy(
                update={
                    "ambient_defaults_c": std.eac_rules.ambient_defaults_c.model_copy(
                        update={"default_installation_method": {1: "x"}}
                    )
                }
            )
        }
    )
    s_lit_str = std.model_copy(
        update={
            "eac_rules": std.eac_rules.model_copy(
                update={
                    "ambient_defaults_c": std.eac_rules.ambient_defaults_c.model_copy(
                        update={"default_installation_method": {"1": "x"}}
                    )
                }
            )
        }
    )
    assert standards_fingerprint(s_lit_int, None) != standards_fingerprint(s_lit_str, None)

    s_dev_str_curve = std.model_copy(
        update={
            "devices": std.devices.model_copy(
                update={"devices": {k.value: v for k, v in std.devices.devices.items()}}
            )
        }
    )
    s_dev_str_rating = std.model_copy(
        update={
            "devices": std.devices.model_copy(
                update={
                    "devices": {
                        k: {str(r): sp for r, sp in sub.items()}
                        for k, sub in std.devices.devices.items()
                    }
                }
            )
        }
    )
    s_tup_cables = std.model_copy(
        update={"cables": std.cables.model_copy(update={"cables": tuple(std.cables.cables)})}
    )
    s_dict_boq = std.model_copy(update={"boq_rates": std.boq_rates.model_dump()})
    s_cur_bytes = std.model_copy(
        update={"boq_rates": std.boq_rates.model_copy(update={"currency": b"EUR"})}
    )
    s_cur_enum = std.model_copy(
        update={"boq_rates": std.boq_rates.model_copy(update={"currency": BreakerCurve.B})}
    )
    s_cur_b_str = std.model_copy(
        update={"boq_rates": std.boq_rates.model_copy(update={"currency": "B"})}
    )
    assert len(
        {
            base_fp,
            standards_fingerprint(s_dev_str_curve, None),
            standards_fingerprint(s_dev_str_rating, None),
            standards_fingerprint(s_tup_cables, None),
            standards_fingerprint(s_dict_boq, None),
            standards_fingerprint(s_cur_bytes, None),
            standards_fingerprint(s_cur_enum, None),
            standards_fingerprint(s_cur_b_str, None),
        }
    ) == 8

    def _with_vat(val: Any) -> StandardsBundle:
        return std.model_copy(
            update={"boq_rates": std.boq_rates.model_copy(update={"vat_rate": val})}
        )

    assert len(
        {
            standards_fingerprint(_with_vat(decimal.Decimal("0")), None),
            standards_fingerprint(_with_vat(b"0"), None),
            standards_fingerprint(_with_vat("0"), None),
            standards_fingerprint(_with_vat({1}), None),
            standards_fingerprint(_with_vat([1]), None),
        }
    ) == 5

    # Strictly validated nested subclasses (I3-F2) must route cleanly to C: and stay distinct.
    bdata = {f: getattr(std.boq_rates, f) for f in CyprusBoqRates.model_fields}

    class SubBoqOverrideMethod(CyprusBoqRates):
        def get_cable_rate(self, size_mm2: float) -> float:
            return 999.0

    class SubBoqExcluded(CyprusBoqRates):
        hidden_fee: float = Field(default=10.0, exclude=True)

    class SubBoqA(CyprusBoqRates):
        custom_fee: float = 10.0

    class SubBoqB(CyprusBoqRates):
        custom_fee: float = 10.0

    class AllowBoqRates(CyprusBoqRates):
        model_config = ConfigDict(extra="allow")

    def _wrap_boq(boq: CyprusBoqRates) -> StandardsBundle:
        return StandardsBundle(
            cables=std.cables,
            devices=std.devices,
            eac_rules=std.eac_rules,
            room_templates=std.room_templates,
            boq_rates=boq,
        )

    pnan = struct.unpack("!d", bytes.fromhex("7ff8000000000000"))[0]
    nnan = struct.unpack("!d", bytes.fromhex("fff8000000000000"))[0]
    subclass_fps = [
        base_fp,
        standards_fingerprint(_wrap_boq(SubBoqOverrideMethod(**bdata)), None),
        standards_fingerprint(_wrap_boq(SubBoqExcluded(**bdata, hidden_fee=1.0)), None),
        standards_fingerprint(_wrap_boq(SubBoqExcluded(**bdata, hidden_fee=2.0)), None),
        standards_fingerprint(_wrap_boq(SubBoqA(**bdata, custom_fee=10.0)), None),
        standards_fingerprint(_wrap_boq(SubBoqB(**bdata, custom_fee=10.0)), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata)), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, m={1: "x"})), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, m={"1": "x"})), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, k={(pnan, 1): 1.0})), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, k={(nnan, 1): 1.0})), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, seq=(1, 2))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, seq=[1, 2])), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, seq={1, 2})), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, raw=b"abc")), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, raw="abc")), None),
    ]
    assert len(set(subclass_fps)) == len(subclass_fps)

    # Depth guard (>16) rejects cyclic & deeply nested dicts without RecursionError.
    cyclic: dict[str, Any] = {}
    cyclic["self"] = cyclic
    assert session_cache_mod._is_exact_standards_tree(cyclic) is False
    deep_dict: Any = 1.0
    for _ in range(18):
        deep_dict = {"nested": deep_dict}
    assert session_cache_mod._is_exact_standards_tree(deep_dict) is False
    s_deep = _wrap_boq(AllowBoqRates(**bdata, deep=deep_dict))
    deep_fp = standards_fingerprint(s_deep, None)
    assert deep_fp == canonical_sha256((resolved, "C:" + canonical_sha256(s_deep)))
    assert deep_fp != base_fp

    # Live run_phase2_pipeline parity in an isolated copied standards directory.
    tmp_std = tmp_path / "std_copy"
    shutil.copytree(resolve_standards_dir(None), tmp_std)
    try:
        clear_standards_cache()
        clear_session_caches()
        live_std = load_standards(tmp_std)
        bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)

        # (1) per_point_eur "lighting_point" vs b"lighting_point" (no silent BOQ divergence).
        ov_pp = DesignOverrides(boq_pricing_mode="cyprus_per_point")
        orig_pp = dict(live_std.boq_rates.per_point_eur)
        live_std.boq_rates.per_point_eur = {
            k: (500.0 if k == "lighting_point" else v) for k, v in orig_pp.items()
        }
        run_phase2_pipeline(bldg, overrides=ov_pp, standards_dir=tmp_std, use_cache=True)
        live_std.boq_rates.per_point_eur = {
            (b"lighting_point" if k == "lighting_point" else k): (
                500.0 if k == "lighting_point" else v
            )
            for k, v in orig_pp.items()
        }
        r_pp_cold = run_phase2_pipeline(
            bldg, overrides=ov_pp, standards_dir=tmp_std, use_cache=False
        )
        r_pp_cached = run_phase2_pipeline(
            bldg, overrides=ov_pp, standards_dir=tmp_std, use_cache=True
        )
        assert r_pp_cached.design.boq.grand_total_eur == r_pp_cold.design.boq.grand_total_eur
        live_std.boq_rates.per_point_eur = orig_pp

        # (2) SubBoqOverrideMethod (zero extra fields) matches cold total, not stale base S5 hit.
        clear_session_caches()
        r_base = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        orig_boq = live_std.boq_rates
        live_std.boq_rates = SubBoqOverrideMethod(
            **{f: getattr(orig_boq, f) for f in CyprusBoqRates.model_fields}
        )
        r_sub_cold = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=False)
        r_sub_cached = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        assert r_sub_cold.design.boq.grand_total_eur > r_base.design.boq.grand_total_eur
        assert r_sub_cached.design.boq.grand_total_eur == r_sub_cold.design.boq.grand_total_eur
        live_std.boq_rates = orig_boq

        # (3) cg_grouping str keys raise TypeError matching cold (never a stale S5 hit).
        clear_session_caches()
        orig_cg = dict(live_std.cables.cg_grouping)
        run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        live_std.cables.cg_grouping = {str(k): v for k, v in orig_cg.items()}
        with pytest.raises(TypeError):
            run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=False)
        with pytest.raises(TypeError):
            run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        live_std.cables.cg_grouping = orig_cg
    finally:
        clear_standards_cache()
        clear_session_caches()


def test_standards_fingerprint_slot_models_cycles_private_and_scalar_subclasses(
    tmp_path: Path,
) -> None:
    """I4-F1..I4-F4: Per-slot models, cyclic C:, private/computed attrs & scalar subclasses."""
    from pathlib import PurePosixPath

    from pydantic import PrivateAttr, computed_field

    from cyelec.models.building import RoomType
    from cyelec.models.electrical import BreakerCurve
    from cyelec.standards_loader import (
        CyprusBoqRates,
        DeviceSpec,
        StandardsBundle,
        VoltageDropLimits,
    )

    std = load_standards(None)
    resolved = str(resolve_standards_dir(None).resolve())
    base_fp = standards_fingerprint(std, None)
    bdata = {f: getattr(std.boq_rates, f) for f in CyprusBoqRates.model_fields}

    def _c_fp(bundle: StandardsBundle) -> str:
        return canonical_sha256((resolved, "C:" + canonical_sha256(bundle)))

    def _wrap_boq(boq: CyprusBoqRates) -> StandardsBundle:
        return StandardsBundle(
            cables=std.cables,
            devices=std.devices,
            eac_rules=std.eac_rules,
            room_templates=std.room_templates,
            boq_rates=boq,
        )

    # I4-F1: Wrong exact BaseModel across Model, list[Model], dict[Enum,Model],
    # and dict[Enum,dict[int,Model]].
    vd1 = VoltageDropLimits(lighting=3.0, power=5.0)
    vd2 = VoltageDropLimits(lighting=99.0, power=88.0)
    ds1 = DeviceSpec(zs_max_ohm=1.2, i2t_a2s=340.0)
    swapped_bundles = [
        std.model_copy(update={"boq_rates": vd1}),
        std.model_copy(update={"boq_rates": vd2}),
        std.model_copy(update={"boq_rates": ds1}),
        std.model_copy(
            update={"cables": std.boq_rates.model_copy(update={"per_point_eur": {1: 5.0}})}
        ),
        std.model_copy(
            update={"cables": std.boq_rates.model_copy(update={"per_point_eur": {"1": 5.0}})}
        ),
        std.model_copy(
            update={"cables": std.cables.model_copy(update={"aluminium_cables": [vd1]})}
        ),
        std.model_copy(
            update={"cables": std.cables.model_copy(update={"aluminium_cables": [ds1]})}
        ),
        std.model_copy(
            update={
                "devices": std.devices.model_copy(
                    update={"devices": {BreakerCurve.B: {6: vd1}}}
                )
            }
        ),
        std.model_copy(
            update={
                "room_templates": std.room_templates.model_copy(
                    update={"rooms": {RoomType.BEDROOM: ds1}}
                )
            }
        ),
    ]
    swapped_fps = []
    for sb in swapped_bundles:
        assert session_cache_mod._is_exact_standards_tree(sb) is False
        fp = standards_fingerprint(sb, None)
        assert fp == _c_fp(sb)
        swapped_fps.append(fp)
    assert len(set([base_fp, *swapped_fps])) == 1 + len(swapped_bundles)

    # I4-F2: Active-ancestor cycle tracking (no RecursionError) + shared non-cyclic DAG equality.
    class AllowBoqRates(CyprusBoqRates):
        model_config = ConfigDict(extra="allow")

    cyc_self: dict[str, Any] = {}
    cyc_self["self"] = cyc_self
    cyc_other: dict[str, Any] = {}
    cyc_other["other"] = cyc_other
    cyc_1: dict[str, Any] = {}
    cyc_1["k"] = cyc_1
    cyc_2a: dict[str, Any] = {}
    cyc_2b: dict[str, Any] = {"k": cyc_2a}
    cyc_2a["k"] = cyc_2b
    cyc_list: list[Any] = []
    cyc_list.append(cyc_list)
    s_cyc_model = std.model_copy()
    object.__setattr__(s_cyc_model, "boq_rates", s_cyc_model)

    sb_cyc_strict = _wrap_boq(AllowBoqRates(**bdata, c=cyc_self))
    sb_cyc_other = _wrap_boq(AllowBoqRates(**bdata, c=cyc_other))
    sb_cyc_1 = _wrap_boq(AllowBoqRates(**bdata, c=cyc_1))
    sb_cyc_2 = _wrap_boq(AllowBoqRates(**bdata, c=cyc_2a))
    sb_cyc_list = _wrap_boq(AllowBoqRates(**bdata, c=cyc_list))
    cycle_fps = [
        standards_fingerprint(sb_cyc_strict, None),
        standards_fingerprint(sb_cyc_other, None),
        standards_fingerprint(sb_cyc_1, None),
        standards_fingerprint(sb_cyc_2, None),
        standards_fingerprint(sb_cyc_list, None),
        standards_fingerprint(s_cyc_model, None),
    ]
    assert len(set(cycle_fps)) == len(cycle_fps)
    assert cycle_fps[0] == _c_fp(sb_cyc_strict)

    shared = {"a": 1}
    assert canonical_sha256({"x": shared, "y": shared}) == canonical_sha256(
        {"x": {"a": 1}, "y": {"a": 1}}
    )

    # I4-F3: __pydantic_private__, @computed_field (incl. cyclic & raising), and rogue __dict__.
    class SubBoqPrivate(CyprusBoqRates):
        _rate: float = PrivateAttr(default=1.0)
        _self_ref: Any = PrivateAttr(default=None)

        def get_cable_rate(self, size_mm2: float) -> float:
            return self._rate

    class SubBoqComputedPrivate(CyprusBoqRates):
        _bonus: float = PrivateAttr(default=1.0)

        @computed_field
        @property
        def computed_bonus(self) -> float:
            return self._bonus

    class SubBoqComputedCycle(CyprusBoqRates):
        @computed_field
        @property
        def loop_self(self) -> Any:
            return self

    class SubBoqComputedErr(CyprusBoqRates):
        @computed_field
        @property
        def broken(self) -> float:
            return float(self.vat_rate) * 2.0

    p1 = SubBoqPrivate(**bdata)
    p1._rate = 1.0
    p2 = SubBoqPrivate(**bdata)
    p2._rate = 999.0
    p_cyc = SubBoqPrivate(**bdata)
    p_cyc._self_ref = p_cyc

    cp1 = SubBoqComputedPrivate(**bdata)
    cp1._bonus = 1.0
    cp2 = SubBoqComputedPrivate(**bdata)
    cp2._bonus = 2.0

    rogue1 = std.boq_rates.model_copy()
    object.__setattr__(rogue1, "rogue", 1)
    rogue2 = std.boq_rates.model_copy()
    object.__setattr__(rogue2, "rogue", 2)

    priv1 = std.boq_rates.model_copy()
    object.__setattr__(priv1, "__pydantic_private__", {"_secret": 1})
    priv2 = std.boq_rates.model_copy()
    object.__setattr__(priv2, "__pydantic_private__", {"_secret": 2})

    err_boq = SubBoqComputedErr.model_construct(
        **{k: v for k, v in bdata.items() if k != "vat_rate"}
    )
    i4_f3_fps = [
        base_fp,
        standards_fingerprint(_wrap_boq(p1), None),
        standards_fingerprint(_wrap_boq(p2), None),
        standards_fingerprint(_wrap_boq(p_cyc), None),
        standards_fingerprint(_wrap_boq(cp1), None),
        standards_fingerprint(_wrap_boq(cp2), None),
        standards_fingerprint(_wrap_boq(SubBoqComputedCycle(**bdata)), None),
        standards_fingerprint(std.model_copy(update={"boq_rates": rogue1}), None),
        standards_fingerprint(std.model_copy(update={"boq_rates": rogue2}), None),
        standards_fingerprint(std.model_copy(update={"boq_rates": priv1}), None),
        standards_fingerprint(std.model_copy(update={"boq_rates": priv2}), None),
        standards_fingerprint(std.model_copy(update={"boq_rates": err_boq}), None),
    ]
    assert len(set(i4_f3_fps)) == len(i4_f3_fps)

    # I4-F4: Subclass identity for int, float (incl. signed NaN / -0.0), str, and Path/PurePath.
    class MyInt(int):
        def __str__(self) -> str:
            return "masked"

    class MyInt2(int):
        pass

    class MyFloat(float):
        pass

    class MyFloat2(float):
        pass

    class MyStr(str):
        def __str__(self) -> str:
            return "masked"

    class MyPath(Path):
        pass

    pnan = struct.unpack("!d", bytes.fromhex("7ff8000000000000"))[0]
    nnan = struct.unpack("!d", bytes.fromhex("fff8000000000000"))[0]
    assert standards_fingerprint(
        std.model_copy(update={"boq_rates": std.boq_rates.model_copy(update={"vat_rate": "0"})}),
        None,
    ) != standards_fingerprint(
        std.model_copy(
            update={"boq_rates": std.boq_rates.model_copy(update={"vat_rate": MyStr("0")})}
        ),
        None,
    )
    scalar_sub_fps = [
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=1)), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyInt(1))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyInt2(1))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=1.0)), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat(1.0))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat2(1.0))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat(pnan))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat(nnan))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat(0.0))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyFloat(-0.0))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x="a")), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyStr("a"))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=Path("x"))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=MyPath("x"))), None),
        standards_fingerprint(_wrap_boq(AllowBoqRates(**bdata, x=PurePosixPath("x"))), None),
    ]
    assert len(set(scalar_sub_fps)) == len(scalar_sub_fps)

    # Live run_phase2_pipeline parity for SubBoqPrivate and HostileVatFloat (isolated copy).
    class NormalFloat(float):
        pass

    class HostileVatFloat(float):
        def __mul__(self, other: float) -> float:
            return float(self) * float(other) + 99_999.0

        def __rmul__(self, other: float) -> float:
            return float(other) * float(self) + 99_999.0

    tmp_std = tmp_path / "std_copy_i4"
    shutil.copytree(resolve_standards_dir(None), tmp_std)
    try:
        clear_standards_cache()
        clear_session_caches()
        live_std = load_standards(tmp_std)
        bldg = generate_benchmark_dxf(BenchmarkTemplate.APARTMENT_3BED)
        orig_boq = live_std.boq_rates
        live_bdata = {f: getattr(orig_boq, f) for f in CyprusBoqRates.model_fields}

        lp1 = SubBoqPrivate(**live_bdata)
        lp1._rate = 1.0
        live_std.boq_rates = lp1
        r_priv1 = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)

        lp2 = SubBoqPrivate(**live_bdata)
        lp2._rate = 999.0
        live_std.boq_rates = lp2
        r_priv2_cold = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=False)
        r_priv2_warm = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        assert r_priv2_cold.design.boq.grand_total_eur > r_priv1.design.boq.grand_total_eur
        assert r_priv2_warm.design.boq.grand_total_eur == r_priv2_cold.design.boq.grand_total_eur

        clear_session_caches()
        live_std.boq_rates = orig_boq.model_copy(update={"vat_rate": NormalFloat(0.19)})
        r_norm = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        live_std.boq_rates = orig_boq.model_copy(update={"vat_rate": HostileVatFloat(0.19)})
        r_host_cold = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=False)
        r_host_warm = run_phase2_pipeline(bldg, standards_dir=tmp_std, use_cache=True)
        assert r_host_cold.design.boq.grand_total_eur > r_norm.design.boq.grand_total_eur
        assert r_host_warm.design.boq.grand_total_eur == r_host_cold.design.boq.grand_total_eur
        live_std.boq_rates = orig_boq
    finally:
        clear_standards_cache()
        clear_session_caches()
