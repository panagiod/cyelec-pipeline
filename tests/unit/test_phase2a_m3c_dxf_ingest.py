"""Unit & differential parity tests for M3c (`P2-E1`, `P2-E2`, `P2-E3`).

Covers:
  - P2-E1: Single-pass chunked DXF preflight scanner, streaming line-by-line decoder/sanitizer,
    streaming ENTITIES extractor (`>14 MB` flat-RAM `tracemalloc` check), duplicate
    `_read_sanitized_copy` guard, binary bypass guard, `doc.audit()` gating, and proxy parity.
  - P2-E2: Bounded layer role bitmask cache, mutation/GC-safe `_role_matches`, accent-sensitive
    explicit `DxfLayerMapping`, truthiness of `[""]`, single `INSERT.virtual_entities()` explosion
    (incl. nested-only, `ATTDEF`-only, truncation fallback, Paper Space, mid-stream exceptions,
    0-vertex `LWPolyline`, whole-polyline `>120` vertex break), and thread safety.
  - P2-E3: `_extract_axis_rectangles` `O((H+V) log V)` parity, `strip_interior_pergola_rafters`
    binning & asymmetric `0.90` length ratio, `filter_non_room_polygons` `STRtree` + live
    `keep_mask` ordering, `_RoomSpatialIndex` / `_find_containing_room` Shapely 2.2.0 trap guards,
    `_exceeds_overlap_ratio` anti-double-counting, pergola reuse/defer gating, and
    `plan_splitter._build_clusters` negative/`0`/`NaN`/`+inf` & Cyprus `CGRS93` parity.
"""

from __future__ import annotations

import gc
import hashlib
import math
import random
import re
import stat
import threading
import tracemalloc
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import ezdxf
import pytest
from ezdxf.entities.insert import Insert
from shapely.geometry import Point, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import unary_union

from cyelec.ingest import dxf_ingest, dxf_sanitize
from cyelec.ingest.arch_room_geometry import (
    filter_non_room_polygons,
    strip_interior_pergola_rafters,
)
from cyelec.ingest.arch_symbols import _extract_axis_rectangles, _Rect2D
from cyelec.ingest.dxf import layers as dxf_layers
from cyelec.ingest.dxf import rooms_and_openings as dxf_rao
from cyelec.ingest.dxf import scanner as dxf_scanner
from cyelec.ingest.dxf.geometry import _find_containing_room, _RoomSpatialIndex
from cyelec.ingest.plan_splitter import _build_clusters
from cyelec.models.building import DxfLayerMapping, Point2D, Room, RoomType
from cyelec.standards_loader import load_standards

# ---------------------------------------------------------------------------
# Reference pure-Python helpers (exact pre-M3c formulas for parity checking)
# ---------------------------------------------------------------------------


def _ref_extract_axis_rectangles(
    segs: list[tuple[float, float, float, float]],
    *,
    tol_mm: float = 45.0,
) -> list[_Rect2D]:
    horz: list[tuple[float, float, float]] = []
    vert: list[tuple[float, float, float]] = []
    for x0, y0, x1, y1 in segs:
        dx, dy = abs(x1 - x0), abs(y1 - y0)
        if dx >= 120.0 and dy <= 15.0:
            horz.append(((y0 + y1) * 0.5, min(x0, x1), max(x0, x1)))
        elif dy >= 120.0 and dx <= 15.0:
            vert.append(((x0 + x1) * 0.5, min(y0, y1), max(y0, y1)))
    if len(horz) < 2 or len(vert) < 2 or len(horz) > 250 or len(vert) > 250:
        return []
    rects: list[_Rect2D] = []
    seen: set[tuple[int, int, int, int]] = set()
    for i in range(len(horz)):
        y1, xa0, xa1 = horz[i]
        for j in range(i + 1, len(horz)):
            y2, xb0, xb1 = horz[j]
            if not (120.0 <= abs(y2 - y1) <= 3500.0):
                continue
            if abs(xa0 - xb0) > tol_mm or abs(xa1 - xb1) > tol_mm:
                continue
            lo_y, hi_y = (y1, y2) if y1 < y2 else (y2, y1)
            lo_x = (xa0 + xb0) * 0.5
            hi_x = (xa1 + xb1) * 0.5
            if not (120.0 <= (hi_x - lo_x) <= 4500.0):
                continue
            if not any(
                abs(vx - lo_x) <= tol_mm and vy0 <= lo_y + tol_mm and vy1 >= hi_y - tol_mm
                for vx, vy0, vy1 in vert
            ):
                continue
            if not any(
                abs(vx - hi_x) <= tol_mm and vy0 <= lo_y + tol_mm and vy1 >= hi_y - tol_mm
                for vx, vy0, vy1 in vert
            ):
                continue
            key = (round(lo_x / 60), round(lo_y / 60), round(hi_x / 60), round(hi_y / 60))
            if key not in seen:
                seen.add(key)
                rects.append(_Rect2D(lo_x, lo_y, hi_x, hi_y))
                if len(rects) >= 60:
                    return rects
    return rects


def _ref_strip_pergola(
    lines: list[tuple[Point2D, Point2D]],
    *,
    min_rafters: int = 4,
    min_spacing_mm: float = 300.0,
    max_spacing_mm: float = 900.0,
) -> list[tuple[Point2D, Point2D]]:
    if len(lines) < min_rafters:
        return lines
    by_bucket: dict[int, list[tuple[int, float, float, float]]] = {}
    for idx, (p0, p1) in enumerate(lines):
        dx = p1.x_mm - p0.x_mm
        dy = p1.y_mm - p0.y_mm
        ln = math.hypot(dx, dy)
        if ln < 500.0:
            continue
        ang = math.degrees(math.atan2(dy, dx)) % 180.0
        bucket = round(ang / 3.0) % 60
        ux, uy = dx / ln, dy / ln
        mx, my = 0.5 * (p0.x_mm + p1.x_mm), 0.5 * (p0.y_mm + p1.y_mm)
        nx, ny = -uy, ux
        by_bucket.setdefault(bucket, []).append((idx, mx * nx + my * ny, mx * ux + my * uy, ln))
    drop: set[int] = set()
    for items in by_bucket.values():
        if len(items) < min_rafters:
            continue
        visited = [False] * len(items)
        for i in range(len(items)):
            if visited[i]:
                continue
            _, _, t0, ln0 = items[i]
            grp = [
                j
                for j in range(len(items))
                if abs(items[j][2] - t0) <= 180.0 and 0.90 <= (items[j][3] / ln0) <= 1.10
            ]
            if len(grp) < min_rafters:
                continue
            grp.sort(key=lambda j: items[j][1])
            rafters: list[list[int]] = []
            cur = [grp[0]]
            for j in grp[1:]:
                if items[j][1] - items[cur[-1]][1] <= 130.0:
                    cur.append(j)
                else:
                    rafters.append(cur)
                    cur = [j]
            rafters.append(cur)
            if len(rafters) < min_rafters:
                continue
            centers = [sum(items[j][1] for j in r) / len(r) for r in rafters]

            def _flush(
                ch: list[int], _r: list[list[int]] = rafters, _it: Any = items, _v: Any = visited
            ) -> None:
                if len(ch) >= min_rafters:
                    for ri in ch[1:-1]:
                        for j in _r[ri]:
                            drop.add(_it[j][0])
                            _v[j] = True

            chain = [0]
            for ri in range(1, len(rafters)):
                gap = centers[ri] - centers[chain[-1]]
                if min_spacing_mm <= gap <= max_spacing_mm:
                    chain.append(ri)
                else:
                    _flush(chain)
                    chain = [ri]
            _flush(chain)
    if not drop:
        return lines
    return [seg for idx, seg in enumerate(lines) if idx not in drop]


def _make_dummy_room(rid: str, poly: Polygon) -> Room:
    coords = (
        [(0.0, 0.0), (1000.0, 0.0), (1000.0, 1000.0), (0.0, 1000.0)]
        if poly.is_empty
        else [(float(x), float(y)) for x, y in list(poly.exterior.coords)[:-1]]
    )
    safe_coords = [
        Point2D(
            x_mm=x if math.isfinite(x) else 0.0,
            y_mm=y if math.isfinite(y) else 0.0,
        )
        for x, y in coords
    ]
    area = max(float(poly.area) / 1_000_000.0, 0.01) if not poly.is_empty else 1.0
    if not math.isfinite(area):
        area = 1.0
    return Room(
        id=rid,
        raw_label=f"Room {rid}",
        normalized_type=RoomType.BEDROOM,
        polygon_mm=safe_coords,
        area_m2=round(area, 3),
        floor="GF",
    )


def _write_simple_room_dxf(path: Path, *, version: str = "R2018") -> None:
    doc = ezdxf.new(version)
    doc.header["$INSUNITS"] = 4
    msp = doc.modelspace()
    msp.add_lwpolyline(
        [(0, 0), (4000, 0), (4000, 3500), (0, 3500)],
        close=True,
        dxfattribs={"layer": "A-ROOM"},
    )
    msp.add_text("BEDROOM", dxfattribs={"layer": "A-TEXT", "insert": (2000, 1750)})
    doc.saveas(path)


# ===========================================================================
# P2-E1: Single-Pass Preflight, Streaming Sanitizer & Entity Extraction
# ===========================================================================


class TestP2E1PreflightAndStreaming:
    @pytest.mark.parametrize("chunk_size", [1, 3, 7, 11, 16, 64, 262_144])
    def test_entities_section_chunk_boundaries(self, tmp_path: Path, chunk_size: int) -> None:
        cases = [
            (b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n", True),
            (b"0\r\nSECTION\r\n2\r\nENTITIES\r\n0\r\nENDSEC\r\n", True),
            (b"0\nSECTION\n2\nENTITIES\r\n0\nENDSEC\n", True),
            (b"ENTITIES\n0\nEOF\n", False),
            (b"0\nENTITIES", False),
            (b"0\rENTITIES\r0\rEOF\r", False),
            (b"0\n ENTITIES\n0\nEOF\n", False),
            (b"AutoCAD Binary DXF\r\n\x1a\x00dummy", True),
        ]
        for idx, (payload, expected) in enumerate(cases):
            p = tmp_path / f"ent_{idx}.dxf"
            p.write_bytes(payload)
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=chunk_size)
            assert pf.has_entities_section is expected, f"case={idx} chunk={chunk_size}"
            assert pf.sha256_hex == hashlib.sha256(payload).hexdigest()
            assert pf.file_size == len(payload)
            if chunk_size == 262_144:
                assert dxf_sanitize.has_dxf_entities_section(p) is expected

    @pytest.mark.parametrize("chunk_size", [1, 5, 19, 20, 21, 64])
    def test_raw_proxy_count_non_overlapping_across_chunks(
        self, tmp_path: Path, chunk_size: int
    ) -> None:
        payloads = [
            b"0\nACAD_PROXY_ENTITY\nACAD_PROXY_ENTITY\n0\nEOF\n",  # overlapping -> 1
            b"0\r\nACAD_PROXY_ENTITY\r\nACAD_PROXY_ENTITY\r\n",  # overlapping CRLF -> 1
            b"0\nACAD_PROXY_ENTITY\n\nACAD_PROXY_ENTITY\n",  # separate -> 2
            b"0\nACAD_PROXY_ENTITY\n\r\nACAD_PROXY_ENTITY\r\n",  # mixed -> 2
            b"0\nACAD_PROXY_ENTITY\n0\nACAD_PROXY_ENTITY\n0\nACAD_PROXY_ENTITY\r\n",  # 3
            b"ACAD_PROXY_ENTITY\n",  # no leading newline -> 0
            b"AutoCAD Binary DXF\r\n\x1a\x00\nACAD_PROXY_ENTITY\n",  # binary -> 0
        ]
        for idx, data in enumerate(payloads):
            p = tmp_path / f"proxy_{idx}.dxf"
            p.write_bytes(data)
            expected = (
                0
                if data.startswith(b"AutoCAD Binary DXF")
                else len(re.findall(rb"(?:\r?\n)ACAD_PROXY_ENTITY(?:\r?\n)", data))
            )
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=chunk_size)
            assert pf.raw_proxy_count == expected, f"idx={idx} chunk={chunk_size}"

    @pytest.mark.parametrize("chunk_size", [1, 4, 17, 1024, 16_384, 262_144])
    def test_cp1253_greek_run_exact_state_machine_no_overlap_false_positive(
        self, tmp_path: Path, chunk_size: int
    ) -> None:
        # 1. Valid 3-byte CP1253 Greek run ("ΑΒΓ" = c1 c2 c3) split across chunks
        p_valid = tmp_path / "cp_valid.dxf"
        p_valid.write_bytes(b"0\nSECTION\n9\n$ACADVER\n1\nAC1015\n1\n\xc1\xc2\xc3\n0\nEOF\n")
        pf_valid = dxf_sanitize._scan_dxf_preflight(p_valid, chunk_size=chunk_size)
        assert pf_valid.has_cp1253_greek_run is True
        assert dxf_sanitize._detect_legacy_dxf_encoding(p_valid, _preflight=pf_valid) == "cp1253"

        # 2. Long 4096-byte Greek run invalidated by trailing 0x80 MUST return False
        p_long_bad = tmp_path / "cp_long_bad.dxf"
        p_long_bad.write_bytes(b"AC1015\n" + (b"\xc1\xc2\xc3\xc4" * 1024) + b"\x80\n0\nEOF\n")
        pf_bad = dxf_sanitize._scan_dxf_preflight(p_long_bad, chunk_size=chunk_size)
        assert pf_bad.has_cp1253_greek_run is False
        assert dxf_sanitize._detect_legacy_dxf_encoding(p_long_bad, _preflight=pf_bad) is None

        # 3. Unassigned CP1253 byte 0xD2 / 0xFF invalidates run
        p_unassigned = tmp_path / "cp_d2.dxf"
        p_unassigned.write_bytes(b"AC1015\n\xc1\xc2\xd2\xc3\n")
        pf_un = dxf_sanitize._scan_dxf_preflight(p_unassigned, chunk_size=chunk_size)
        assert pf_un.has_cp1253_greek_run is False

    def test_cp1253_run_crossing_16387_header_boundary(self, tmp_path: Path) -> None:
        # Place 2 Greek bytes at indices 16385..16386 and 3rd byte at index 16387
        prefix = b"AC1015\n" + b"a" * (16_385 - 7)
        p_ok = tmp_path / "hdr_split_ok.dxf"
        p_ok.write_bytes(prefix + b"\xc1\xc2\xc3\n")
        assert dxf_sanitize._scan_dxf_preflight(p_ok).has_cp1253_greek_run is True

        p_bad = tmp_path / "hdr_split_bad.dxf"
        p_bad.write_bytes(prefix + b"\xc1\xc2\xc3\x80\n")
        assert dxf_sanitize._scan_dxf_preflight(p_bad).has_cp1253_greek_run is False

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 5])
    def test_split_multibyte_utf8_and_gb18030_4byte_with_ascii_trail(
        self, tmp_path: Path, chunk_size: int
    ) -> None:
        # 2-byte Σ, 3-byte 电, 4-byte 😀
        utf8_bytes = "0\nTEXT\n1\nΣΑΛΟΝΙ 电 😀\n0\nEOF\n".encode()
        p_utf = tmp_path / "utf8_multi.dxf"
        p_utf.write_bytes(utf8_bytes)
        assert dxf_sanitize._scan_dxf_preflight(p_utf, chunk_size=chunk_size).is_valid_utf8 is True

        p_trunc = tmp_path / "utf8_trunc.dxf"
        p_trunc.write_bytes(b"abc\xf0\x9f\x98")
        assert (
            dxf_sanitize._scan_dxf_preflight(p_trunc, chunk_size=chunk_size).is_valid_utf8 is False
        )

        # GB18030 4-byte sequence \x81\x30\x81\x30 contains ASCII '0' (0x30) trail bytes!
        p_gb = tmp_path / "gb4.dxf"
        p_gb.write_bytes(b"AC1015\nANSI_936\n\x81\x30\x81\x30\n0\nEOF\n")
        pf_gb = dxf_sanitize._scan_dxf_preflight(p_gb, chunk_size=chunk_size)
        assert pf_gb.is_valid_utf8 is False
        assert pf_gb.can_decode_legacy_codepage is True

        p_gb_bad = tmp_path / "gb4_bad.dxf"
        p_gb_bad.write_bytes(b"AC1015\nANSI_936\n\x81\x30\x81")
        pf_gb_bad = dxf_sanitize._scan_dxf_preflight(p_gb_bad, chunk_size=chunk_size)
        assert pf_gb_bad.can_decode_legacy_codepage is False

    def test_bom_16387_header_offset_exact_parity(self, tmp_path: Path) -> None:
        # Put ANSI_1253 starting at byte 16379 of BOM-prefixed file:
        # raw[:16384] ends at 16384 (cuts ANSI_1253 -> None), raw[3:16387] has full ANSI_1253!
        token = b"ANSI_1253"
        pad_len = 16_387 - 3 - len(token)
        payload = b"\xef\xbb\xbf" + (b"x" * pad_len) + token + b"\n0\nEOF\n"
        assert len(payload[:16_387]) == 16_387
        assert token not in payload[:16_384]
        assert token in payload[3:16_387]

        p = tmp_path / "bom_offset.dxf"
        p.write_bytes(payload)
        for cs in (16, 16_384, 262_144):
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=cs)
            assert pf.had_bom is True
            assert pf.header_codepage is None
            assert pf.nobom_codepage == "cp1253"

    def test_line_separators_cr_only_unicode_breaks_and_empty_inputs(self, tmp_path: Path) -> None:
        # Empty / BOM-only / NUL-only yield 0 lines -> sanitize returns False
        for name, data in (
            ("empty.dxf", b""),
            ("bom_only.dxf", b"\xef\xbb\xbf"),
            ("nul_only.dxf", b"\x00\x01\x02"),
        ):
            p = tmp_path / name
            p.write_bytes(data)
            assert dxf_sanitize.sanitize_dxf_text_file(p) is False
            assert p.read_bytes() == data

        # Single dangling group code line "0\n" -> dropped then "0\nEOF\n" appended
        p_single = tmp_path / "single_zero.dxf"
        p_single.write_bytes(b"0\n")
        assert dxf_sanitize.sanitize_dxf_text_file(p_single) is True
        assert p_single.read_text(encoding="utf-8") == "0\nEOF\n"

        # CR-only, mixed CRLF/LF, and Unicode NEL (\x85) / LS (\u2028) / PS (\u2029)
        samples = [
            b"0\rSECTION\r1\rhello\rworld\r0\rEOF\r",
            "0\nTEXT\n1\na\u2028b\u2029c\x85\n0\nEOF\n".encode("utf-8"),
            "0\nTEXT\n1\ntrail\u2028".encode("utf-8"),
            b"0\r\nTEXT\r\n1\r\nfoo\r\nbar\r\n999\r\n",
        ]
        for idx, raw in enumerate(samples):
            p = tmp_path / f"sep_{idx}.dxf"
            p.write_bytes(raw)
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=5)
            st = dxf_sanitize._DecodeState()
            streamed = list(dxf_sanitize._iter_decoded_dxf_lines(p, pf, st, chunk_size=5))
            ref_text, ref_reenc = dxf_sanitize._decode_dxf_bytes(raw)
            assert streamed == ref_text.splitlines(), f"sample {idx}"
            assert st.reencoded is ref_reenc, f"sample {idx} reencoded"

    def test_ansi_936_trigger_window_and_reencoded_trailing_newline(self, tmp_path: Path) -> None:
        # 1. Double-encoded GB18030 CJK word ("卧室" = bedroom)
        cjk_double = "卧室".encode("gb18030").decode("latin-1").encode("utf-8")
        raw_cjk = b"9\n$DWGCODEPAGE\n3\nANSI_936\n1\n" + cjk_double + b"\n0\nEOF\n"
        p_cjk = tmp_path / "gbk_cjk.dxf"
        p_cjk.write_bytes(raw_cjk)
        assert dxf_sanitize.sanitize_dxf_text_file(p_cjk) is True
        assert "卧室" in p_cjk.read_text(encoding="utf-8")

        # 2. ANSI_936 + UTF-8 degree sign 60° (no CJK repair):
        #    with trailing \n -> reencoded=True; without trailing \n -> reencoded=False
        base_deg = "9\n$DWGCODEPAGE\n3\nANSI_936\n1\n60°\n0\nEOF".encode()
        p_no_nl = tmp_path / "gbk_no_nl.dxf"
        p_no_nl.write_bytes(base_deg)
        assert dxf_sanitize.sanitize_dxf_text_file(p_no_nl) is False

        p_with_nl = tmp_path / "gbk_with_nl.dxf"
        p_with_nl.write_bytes(base_deg + b"\n")
        assert dxf_sanitize.sanitize_dxf_text_file(p_with_nl) is True

        # 3. Exact 32,768-char window boundary (CRLF counts as 2 chars!)
        hdr = b"ANSI_936\r\n"  # 10 chars
        for pad_len in (32_757, 32_758):
            raw = hdr + (b"a" * pad_len) + "°".encode()
            p = tmp_path / f"gbk_win_{pad_len}.dxf"
            p.write_bytes(raw)
            pf = dxf_sanitize._scan_dxf_preflight(p)
            st = dxf_sanitize._DecodeState()
            streamed = list(dxf_sanitize._iter_decoded_dxf_lines(p, pf, st))
            ref_text, ref_reenc = dxf_sanitize._decode_dxf_bytes(raw)
            assert streamed == ref_text.splitlines()
            assert st.reencoded is ref_reenc

    def test_clean_file_in_readonly_dir_untouched(self, tmp_path: Path) -> None:
        ro_dir = tmp_path / "readonly"
        ro_dir.mkdir()
        p = ro_dir / "clean.dxf"
        original = b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n"
        p.write_bytes(original)
        mtime_before = p.stat().st_mtime_ns
        ro_dir.chmod(stat.S_IRUSR | stat.S_IXUSR)
        try:
            assert dxf_sanitize.sanitize_dxf_text_file(p) is False
            assert p.read_bytes() == original
            assert p.stat().st_mtime_ns == mtime_before
            assert [f.name for f in ro_dir.iterdir()] == ["clean.dxf"]
        finally:
            ro_dir.chmod(stat.S_IRWXU)

    def test_stream_extract_all_entity_types_and_quirks(self, tmp_path: Path) -> None:
        long_layer = "L" * 150
        lines = [
            "stray_parity_shift_line",
            "0",
            "SECTION",
            "2",
            "ENTITIES",
            # LINE
            "0",
            "LINE",
            "8",
            long_layer,
            "10",
            "0",
            "20",
            "0",
            "11",
            "1000",
            "21",
            "0",
            # Paperspace LINE (skipped)
            "0",
            "LINE",
            "67",
            "1",
            "10",
            "0",
            "20",
            "0",
            "11",
            "500",
            "21",
            "500",
            # LWPOLYLINE (closed)
            "0",
            "LWPOLYLINE",
            "8",
            "A-WALL",
            "70",
            "1",
            "10",
            "0",
            "20",
            "0",
            "10",
            "2000",
            "20",
            "0",
            "10",
            "2000",
            "20",
            "2000",
            # ARC & CIRCLE
            "0",
            "ARC",
            "8",
            "A-DOOR",
            "10",
            "100",
            "20",
            "100",
            "40",
            "800",
            "50",
            "0",
            "51",
            "90",
            "0",
            "CIRCLE",
            "8",
            "SYM",
            "10",
            "500",
            "20",
            "500",
            "40",
            "150",
            # TEXT with 11/21 alignment (halign=1) + stray unstripped continuation
            "0",
            "TEXT",
            "8",
            "A-TEXT",
            "10",
            "10",
            "20",
            "20",
            "11",
            "300",
            "21",
            "400",
            "72",
            "1",
            "1",
            "LINE1",
            "  indented continuation  ",
            # MTEXT with 3 + 1 chunks
            "0",
            "MTEXT",
            "8",
            "A-TEXT",
            "10",
            "700",
            "20",
            "800",
            "3",
            "HELLO ",
            "1",
            "WORLD",
            # SPLINE -> open LWPOLYLINE
            "0",
            "SPLINE",
            "8",
            "A-WALL",
            "10",
            "0",
            "20",
            "100",
            "10",
            "500",
            "20",
            "100",
            # Consecutive POLYLINE without SEQEND -> first is discarded without flush!
            "0",
            "POLYLINE",
            "8",
            "DROPPED-POLY",
            "0",
            "VERTEX",
            "10",
            "0",
            "20",
            "0",
            "0",
            "VERTEX",
            "10",
            "999",
            "20",
            "0",
            # Second POLYLINE left unclosed at ENDSEC -> MUST be flushed!
            "0",
            "POLYLINE",
            "8",
            "KEPT-POLY",
            "70",
            "1",
            "0",
            "VERTEX",
            "10",
            "10",
            "20",
            "10",
            "0",
            "VERTEX",
            "10",
            "20",
            "20",
            "10",
            "0",
            "ENDSEC",
            # First $INSUNITS after ENTITIES (< 25,000 lines) with bad group code stops search
            "9",
            "$INSUNITS",
            "70",
            "6",
            "0",
            "EOF",
            "dangling_odd_line",
        ]
        p = tmp_path / "quirks.dxf"
        p.write_text("\n".join(lines), encoding="utf-8")
        doc = dxf_sanitize.extract_clean_dxf_from_entities_section(p)
        assert doc.header["$INSUNITS"] == 6
        ents = list(doc.modelspace())
        layers_found = [e.dxf.layer for e in ents]
        assert "L" * 120 in layers_found
        assert "DROPPED-POLY" not in layers_found
        assert "KEPT-POLY" in layers_found
        texts = [e for e in ents if e.dxftype() == "TEXT"]
        assert len(texts) == 1
        assert texts[0].dxf.text == "LINE1\\P  indented continuation"
        assert (texts[0].dxf.insert.x, texts[0].dxf.insert.y) == (300.0, 400.0)
        mtexts = [e for e in ents if e.dxftype() == "MTEXT"]
        assert len(mtexts) == 1
        # Exact baseline strips group values (`v = lines[i + 1].strip()`) before joining 3 + 1
        assert mtexts[0].text == "HELLOWORLD"
        # LINE + LWPOLY + ARC + CIRCLE + TEXT + MTEXT + SPLINE + KEPT-POLY = 8 entities
        assert len(ents) == 8

        # Verify first 9/$INSUNITS breaks unconditionally even if code != 70
        p_bad_ins = tmp_path / "bad_ins.dxf"
        p_bad_ins.write_text(
            "9\n$INSUNITS\n40\n6\n9\n$INSUNITS\n70\n5\n0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n",
            encoding="utf-8",
        )
        doc2 = dxf_sanitize.extract_clean_dxf_from_entities_section(p_bad_ins)
        assert doc2.header.get("$INSUNITS") != 5

    def test_single_read_sanitized_copy_on_unicode_decode_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Build R2018 DXF with raw CP1253 byte so both strict read_dxf and strict recover raise
        p = tmp_path / "bad_utf8.dxf"
        doc = ezdxf.new("R2018")
        doc.modelspace().add_text("PLACEHOLDER", dxfattribs={"layer": "A-TEXT", "insert": (0, 0)})
        doc.saveas(p)
        p.write_bytes(p.read_bytes().replace(b"PLACEHOLDER", b"\xc1\xc2\xc3\x80"))

        calls = 0

        def _spy_sanitized(dxf_path: Path, **kwargs: Any) -> Any:
            nonlocal calls
            calls += 1
            return None  # Force fall-through to Pass 2 ezdxf_recover.readfile(strict)

        monkeypatch.setattr(dxf_sanitize, "_read_sanitized_copy", _spy_sanitized)
        out_doc, recovered, _errs = dxf_sanitize.read_dxf_resilient(p)
        assert recovered is True
        assert len(out_doc.modelspace()) >= 1
        assert calls == 1

    def test_audit_gating_and_paperspace_proxy_parity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 1. Clean strict DXF: doc.audit() MUST NOT be called
        p_clean = tmp_path / "clean_room.dxf"
        _write_simple_room_dxf(p_clean)
        orig_audit = ezdxf.document.Drawing.audit
        audit_calls = 0

        def _spy_audit(self: Any) -> Any:
            nonlocal audit_calls
            audit_calls += 1
            return orig_audit(self)

        monkeypatch.setattr(ezdxf.document.Drawing, "audit", _spy_audit)
        model, flags = dxf_ingest.ingest_dxf(p_clean, standards=load_standards())
        assert audit_calls == 0
        assert model.source_sha256 == hashlib.sha256(p_clean.read_bytes()).hexdigest()
        assert not any(f.code == "DXF_AUDIT_ERRORS" for f in flags)

        # 2. Paper Space proxy marker on clean <= 14 MB file -> still detected via preflight
        p_proxy = tmp_path / "ps_proxy.dxf"
        _write_simple_room_dxf(p_proxy)
        orig_raw = p_proxy.read_bytes()
        patched_raw = re.sub(
            rb"(\r?\n\s*0\r?\nEOF)",
            rb"\n999\nACAD_PROXY_ENTITY\1",
            orig_raw,
            count=1,
        )
        assert patched_raw != orig_raw
        p_proxy.write_bytes(patched_raw)
        _m2, flags2 = dxf_ingest.ingest_dxf(p_proxy, standards=load_standards())
        assert audit_calls == 0
        assert any(f.code == "DWG_PROXY_ENTITIES_DETECTED" for f in flags2)

        # 3. Recovered sanitized copy with unfixed invalid layer name -> audit runs & flags!
        p_rec = tmp_path / "rec_bad_layer.dxf"
        _write_simple_room_dxf(p_rec)
        raw_b = p_rec.read_bytes()
        # Inject raw non-UTF-8 byte in text AND invalid '*' in layer name
        raw_b = raw_b.replace(b"BEDROOM", b"BED\xd3\xc1\xcb")
        raw_b = raw_b.replace(b"A-TEXT", b"BAD*TEXT")
        p_rec.write_bytes(raw_b)
        _doc_r, was_rec, _errs_r, needs_audit = dxf_sanitize._read_dxf_resilient_with_meta(p_rec)
        assert was_rec is True
        assert needs_audit is True
        _m3, flags3 = dxf_ingest.ingest_dxf(p_rec, standards=load_standards())
        assert audit_calls >= 1
        assert any(f.code == "DXF_RECOVERED" for f in flags3)
        assert any(f.code == "DXF_AUDIT_ERRORS" for f in flags3)

    def test_gt_14mb_streaming_flat_ram_and_bypass_guards(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Build >14_000_000 B ASCII DXF padded with comments in HEADER + 10 LINEs in ENTITIES
        p_big = tmp_path / "giant.dxf"
        comment_block = (b"999\n" + (b"X" * 3995) + b"\n") * 25  # 100,000 B per write
        with p_big.open("wb") as fh:
            fh.write(b"0\nSECTION\n2\nHEADER\n9\n$INSUNITS\n70\n4\n")
            for _ in range(141):
                fh.write(comment_block)  # 14.1 MB
            fh.write(b"0\nENDSEC\n0\nSECTION\n2\nENTITIES\n")
            for k in range(10):
                y = k * 500
                fh.write(f"0\nLINE\n8\nA-WALL\n10\n0\n20\n{y}\n11\n4000\n21\n{y}\n".encode("ascii"))
            fh.write(b"0\nENDSEC\n0\nEOF\n")
        assert p_big.stat().st_size > dxf_sanitize._STREAM_BYPASS_SIZE_BYTES
        assert dxf_sanitize.sanitize_dxf_text_file(p_big) is False

        tracemalloc.start()
        try:
            pf = dxf_sanitize._scan_dxf_preflight(p_big)
            doc, rec, errs, needs_audit = dxf_sanitize._read_dxf_resilient_with_meta(
                p_big, _preflight=pf
            )
            _cur, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        assert pf.raw_proxy_count == 0
        assert pf.has_entities_section is True
        assert rec is True and errs == 1 and needs_audit is False
        assert len(list(doc.modelspace())) == 10
        # Old read_bytes + decode + splitlines held >50 MB for a 14.1 MB file; streaming stays tiny
        assert peak < 10_000_000, f"Unexpected streaming peak memory: {peak:,} bytes"

        orig_extract = dxf_sanitize.extract_clean_dxf_from_entities_section

        # Binary DXF > 14 MB MUST NOT enter extract_clean_dxf_from_entities_section
        p_bin = tmp_path / "giant_bin.dxf"
        with p_bin.open("wb") as fh:
            fh.write(b"AutoCAD Binary DXF\r\n\x1a\x00")
            fh.write(b"\x00" * 14_000_100)
        called_extract = False

        def _fail_extract(*_a: Any, **_kw: Any) -> Any:
            nonlocal called_extract
            called_extract = True
            raise AssertionError("Binary DXF should never enter ASCII stream extractor")

        monkeypatch.setattr(dxf_sanitize, "extract_clean_dxf_from_entities_section", _fail_extract)
        assert dxf_sanitize.has_dxf_entities_section(p_bin) is True
        pf_bin = dxf_sanitize._scan_dxf_preflight(p_bin, compute_sha256=False)
        assert pf_bin.is_binary is True
        with monkeypatch.context() as mp_bin:
            mp_bin.setattr(
                dxf_sanitize,
                "read_dxf",
                lambda *_a, **_kw: (_ for _ in ()).throw(ezdxf.DXFError("invalid binary body")),
            )
            mp_bin.setattr(
                dxf_sanitize.ezdxf_recover,
                "readfile",
                lambda *_a, **_kw: (_ for _ in ()).throw(ezdxf.DXFError("binary not ascii")),
            )
            with pytest.raises(ezdxf.DXFError):
                dxf_sanitize.read_dxf_resilient(p_bin, _preflight=pf_bin)
        assert called_extract is False

        # Verify >14 MB ASCII DXF with <8 geometric entities does NOT stream twice in Pass 3
        p_few = tmp_path / "giant_few.dxf"
        with p_few.open("wb") as fh:
            fh.write(b"0\nSECTION\n2\nHEADER\n")
            for _ in range(141):
                fh.write(comment_block)
            fh.write(
                b"0\nENDSEC\n0\nSECTION\n2\nENTITIES\n"
                b"0\nLINE\n8\nA-WALL\n10\n0\n20\n0\n11\n100\n21\n0\n"
                b"0\nBROKEN_SECTION_NO_VALID_DXF\n0\nENDSEC\n0\nEOF\n"
            )
        extract_calls = 0

        def _count_extract(path: Path, **kwargs: Any) -> Any:
            nonlocal extract_calls
            extract_calls += 1
            return orig_extract(path, **kwargs)

        monkeypatch.setattr(dxf_sanitize, "extract_clean_dxf_from_entities_section", _count_extract)
        monkeypatch.setattr(
            dxf_sanitize,
            "read_dxf",
            lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("force recovery")),
        )
        monkeypatch.setattr(
            dxf_sanitize.ezdxf_recover,
            "readfile",
            lambda *_a, **_kw: (_ for _ in ()).throw(ValueError("force pass3")),
        )
        out_few, rec_few, _ = dxf_sanitize.read_dxf_resilient(p_few)
        assert rec_few is True
        assert len(list(out_few.modelspace())) == 1
        assert extract_calls == 1


# ===========================================================================
# P2-E2: Layer Role Bitmask Cache & Single Block Explosion
# ===========================================================================


class TestP2E2LayerBitmaskAndSingleExplosion:
    def test_layer_bitmask_unicode_exclusions_and_unknown_role(self) -> None:
        samples = [
            "",
            " ",
            "0",
            "A-ROOM",
            "A-ROOM-TEXT",
            "A-WALL",
            "A-WALL-HATCH",
            "A-WALL-TEXT",
            "APARTMENT",
            "CARPORT",
            "DEPART",
            "WALL-DOOR",
            "TEXTURA",
            "A-TEXT-NOTE",
            "Τοίχοι",
            "Πόρτες",
            "Πίνακας",
            "Κλίμακα",
            "δρόμος",
            "İstanbul-STAIR",
            "straße-WAND",
            "ΜΠΕΤΟΝ\u0301",
            "bad\udc80WALL",
            "A-WIND-GLAZ",
            "ΕΙΔΗ-ΥΓΙΕΙΝΗΣ",
            "E-DB-MAIN",
        ]
        roles: tuple[Any, ...] = (
            "rooms",
            "walls",
            "doors",
            "windows",
            "fixtures",
            "text",
            "db",
            "unknown",
        )
        rc = dxf_layers._LayerRoleCache(None)
        for layer in samples:
            up = dxf_layers._normalize_layer_upper(layer)
            exp_rooms = any(t in up for t in dxf_layers._ROOM_LAYER_TOKENS)
            exp_walls = not any(t in up for t in dxf_layers._WALL_EXCLUSION_TOKENS) and any(
                t in up for t in dxf_layers._WALL_LAYER_TOKENS
            )
            exp_doors = any(t in up for t in dxf_layers._DOOR_LAYER_TOKENS)
            exp_wind = any(t in up for t in dxf_layers._WIND_LAYER_TOKENS)
            exp_fixt = any(t in up for t in dxf_layers._FIXT_LAYER_TOKENS)
            exp_text = "TEXTUR" not in up and any(t in up for t in dxf_layers._TEXT_LAYER_TOKENS)
            exp_db = any(t in up for t in dxf_layers._DB_LAYER_TOKENS)
            exp_stairs = any(t in up for t in dxf_layers._STAIR_LAYER_TOKENS)
            expected = {
                "rooms": exp_rooms,
                "walls": exp_walls,
                "doors": exp_doors,
                "windows": exp_wind,
                "fixtures": exp_fixt,
                "text": exp_text,
                "db": exp_db,
                "unknown": False,
            }
            mask = rc.mask(layer)
            for r in roles:
                assert dxf_layers._role_matches(layer, r, None) is expected[r], (layer, r)
                bit = dxf_layers._ROLE_TO_BIT.get(r, 0)
                assert bool(mask & bit) is expected[r], (layer, r)
            assert dxf_layers._is_stair_layer(layer) is exp_stairs
            assert bool(mask & dxf_layers._ROLE_STAIRS) is exp_stairs

        # Arbitrary invalid attribute name must return False (never touch Pydantic internals)
        m = DxfLayerMapping(walls=["CUSTOM"])
        invalid_role: Any = "model_config"
        assert dxf_layers._role_matches("CUSTOM", invalid_role, m) is False

        # Multi-role priority: db precedes text in _infer_layer_role
        assert dxf_layers._infer_layer_role("PANEL-TEXT") == "db"
        assert dxf_layers._infer_layer_role("A-ROOM-TEXT") == "rooms"
        assert dxf_layers._infer_layer_role("A-WALL-TEXT") == "text"

    def test_layer_mapping_live_mutation_gc_reuse_truthiness_and_casefold(self) -> None:
        m = DxfLayerMapping()
        assert dxf_layers._role_matches("A-WALL", "walls", m) is True
        # Mutate list in place (same id(m) and id(m.walls))
        m.walls.append("MY-STRUCT")
        assert dxf_layers._role_matches("MY-STRUCT", "walls", m) is True
        assert dxf_layers._role_matches("A-WALL", "walls", m) is False
        # Reassign attribute (same id(m))
        m.walls = ["OTHER-WALL"]
        assert dxf_layers._role_matches("MY-STRUCT", "walls", m) is False
        assert dxf_layers._role_matches("OTHER-WALL", "walls", m) is True
        # Clear list -> restores heuristic fallback
        m.walls.clear()
        assert dxf_layers._role_matches("A-WALL", "walls", m) is True

        # Truthiness of [""] / ["   "] disables heuristic fallback
        m_blank = DxfLayerMapping(rooms=[""])
        assert dxf_layers._role_matches("A-ROOM", "rooms", m_blank) is False
        assert dxf_layers._role_matches("", "rooms", m_blank) is True
        assert dxf_layers._role_matches("   ", "rooms", m_blank) is True
        rc_blank = dxf_layers._LayerRoleCache(m_blank)
        assert not (rc_blank.mask("A-ROOM") & dxf_layers._ROLE_ROOMS)
        assert bool(rc_blank.mask("  ") & dxf_layers._ROLE_ROOMS)

        # Accent-sensitive strip().casefold() for explicit mapping
        m_gr = DxfLayerMapping(walls=[" Τοίχοι "])
        assert dxf_layers._role_matches("τοίχοι", "walls", m_gr) is True
        assert dxf_layers._role_matches("ΤΟΙΧΟΙ", "walls", m_gr) is False

        # GC / id() reuse safety
        for i in range(50):
            tmp = DxfLayerMapping(walls=[f"L-{i}"])
            assert dxf_layers._role_matches(f"L-{i}", "walls", tmp) is True
            assert dxf_layers._role_matches(f"L-{i - 1}", "walls", tmp) is False
            del tmp
        gc.collect()

        # Bounded per-scan cache size
        rc_big = dxf_layers._LayerRoleCache(None)
        for i in range(dxf_layers._LAYER_ROLE_CACHE_MAX_ENTRIES + 25):
            rc_big.mask(f"UNIQUE-LAYER-{i}")
        assert len(rc_big._cache) == dxf_layers._LAYER_ROLE_CACHE_MAX_ENTRIES

    def test_single_insert_virtual_entities_explosion_and_edge_blocks(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        doc = ezdxf.new("R2018")
        doc.header["$INSUNITS"] = 4

        # Standard classified fixture block (2 instances)
        wc_blk = doc.blocks.new("WC_TOILET")
        wc_blk.add_line((0, 0), (400, 0), dxfattribs={"layer": "0"})
        wc_blk.add_lwpolyline([(0, 0), (400, 0), (400, 600), (0, 600)], close=True)

        # Nested-only block (WC_OUTER -> WC_INNER -> LINE)
        inner_blk = doc.blocks.new("WC_INNER")
        inner_blk.add_line((0, 0), (350, 500))
        outer_blk = doc.blocks.new("WC_OUTER")
        outer_blk.add_blockref("WC_INNER", (0, 0))

        # Empty & ATTDEF-only blocks
        doc.blocks.new("WC_EMPTY")
        att_blk = doc.blocks.new("WC_ATTDEF_ONLY")
        att_blk.add_attdef("TAG1", (0, 0))

        # Anonymous *U block with room ATTRIB (ATTRIB must be read, block not classified)
        anon_blk = doc.blocks.new("*U99")
        anon_blk.add_line((0, 0), (100, 0))

        msp = doc.modelspace()
        msp.add_blockref("WC_TOILET", (500, 500), dxfattribs={"layer": "A-FIXT"})
        msp.add_blockref(
            "WC_TOILET", (1500, 500), dxfattribs={"layer": "A-FIXT", "xscale": -1.0, "rotation": 90}
        )
        msp.add_blockref("WC_OUTER", (2500, 500), dxfattribs={"layer": "A-FIXT"})
        msp.add_blockref("WC_EMPTY", (3000, 500), dxfattribs={"layer": "A-FIXT"})
        msp.add_blockref("WC_ATTDEF_ONLY", (3500, 500), dxfattribs={"layer": "A-FIXT"})
        anon_ref = msp.add_blockref("*U99", (1000, 1000), dxfattribs={"layer": "A-TEXT"})
        anon_ref.add_attrib("ROOM", "BATHROOM", insert=(1000, 1000))

        orig_ve = Insert.virtual_entities
        per_insert_calls: dict[int, int] = {}

        def _spy_ve(self: Insert, *args: Any, **kwargs: Any) -> Iterator[Any]:
            per_insert_calls[id(self)] = per_insert_calls.get(id(self), 0) + 1
            return orig_ve(self, *args, **kwargs)

        monkeypatch.setattr(Insert, "virtual_entities", _spy_ve)

        # Also verifies _iter_resolved_entities accepts non-list iterable (doc.modelspace())
        resolved = list(dxf_layers._iter_resolved_entities(msp))
        # Verify layer "0" inherited parent "A-FIXT"
        assert any(lay == "A-FIXT" and bh == "WC_TOILET" for _e, lay, bh in resolved)

        # Scan with initial scale AND 3 retry scales: ZERO additional virtual_entities() calls!
        for sc in (None, 1000.0, 10.0, 1.0):
            scan = dxf_scanner._scan_dxf_entities(doc, resolved, None, [], scale_override=sc)
            assert any(lbl == "BATHROOM" for lbl, _pt, _lay in scan.text_labels)
            assert len(scan.block_signs) >= 2

        assert per_insert_calls, "expected virtual_entities to run once during explosion"
        assert all(cnt == 1 for cnt in per_insert_calls.values()), per_insert_calls

    def test_insert_fallback_truncation_paperspace_exception_and_120_polyline(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 1. 0-vertex LWPolyline + whole-polyline append before len(xs) >= 120 break
        doc = ezdxf.new("R2018")
        blk = doc.blocks.new("WC_MANY")
        blk.add_lwpolyline([])  # 0 vertices -> must not consume point budget!
        for i in range(59):  # 59 * 2 = 118 points
            blk.add_line((i, 0), (i + 1, 100))
        # Next polyline has 50 vertices ending at x=2000 -> ALL 50 must be appended before break!
        pts = [(100 + k * 2, 100) for k in range(49)] + [(2000, 800)]
        blk.add_lwpolyline(pts)
        # Trailing line far away at x=9000 -> must NOT be included (after >=120 break)
        blk.add_line((9000, 0), (9100, 100))
        ref = doc.modelspace().add_blockref("WC_MANY", (0, 0), dxfattribs={"layer": "A-FIXT"})

        resolved = list(dxf_layers._iter_resolved_entities(list(doc.modelspace())))
        direct, seen, trunc = dxf_scanner._index_resolved_insert_entities(resolved, {ref})
        assert ref in seen and ref not in trunc
        bbox_fast = dxf_scanner._compute_insert_bbox_mm(ref, 1.0, virtual_entities=direct[ref])
        bbox_ref = dxf_scanner._compute_insert_bbox_mm(ref, 1.0)
        assert bbox_fast == bbox_ref
        assert bbox_fast[2] == pytest.approx(2000.0)

        # 2. Truncated explosion (max_entities=12) sets _cyelec_insert_truncated -> falls back!
        resolved_trunc = list(
            dxf_layers._iter_resolved_entities(list(doc.modelspace()), max_entities=12)
        )
        assert len(resolved_trunc) == 12
        _d2, seen2, trunc2 = dxf_scanner._index_resolved_insert_entities(resolved_trunc, {ref})
        assert ref in seen2 and ref in trunc2

        scan_trunc = dxf_scanner._scan_dxf_entities(
            doc, resolved_trunc, None, [], scale_override=1.0
        )
        assert len(scan_trunc.fixture_polys) == 1
        assert scan_trunc.fixture_polys[0][0].bounds[2] == pytest.approx(2000.0)

        # 3. Paper Space resolved list (contains none of modelspace Insert's virtual entities)
        scan_ps = dxf_scanner._scan_dxf_entities(doc, [], None, [], scale_override=1.0)
        assert len(scan_ps.fixture_polys) == 1
        assert scan_ps.fixture_polys[0][0].bounds[2] == pytest.approx(2000.0)

        # 4. Mid-stream exception in virtual_entities(): atomic skip in _iter_resolved_entities,
        #    partial prefix captured cleanly on fallback in _compute_insert_bbox_mm
        doc_err = ezdxf.new("R2018")
        eblk = doc_err.blocks.new("WC_ERR")
        eblk.add_line((0, 0), (600, 500))
        eblk.add_line((100, 100), (700, 600))
        doc_err.modelspace().add_blockref("WC_ERR", (0, 0), dxfattribs={"layer": "A-FIXT"})
        orig_ve = Insert.virtual_entities

        def _boom_ve(self: Insert, *a: Any, **kw: Any) -> Iterator[Any]:
            it = iter(orig_ve(self, *a, **kw))
            yield next(it)
            raise RuntimeError("corrupt sub-entity")

        monkeypatch.setattr(Insert, "virtual_entities", _boom_ve)
        res_err = list(dxf_layers._iter_resolved_entities(list(doc_err.modelspace())))
        assert res_err == []  # Atomic per-insert skip preserved
        scan_err = dxf_scanner._scan_dxf_entities(doc_err, res_err, None, [], scale_override=1.0)
        assert len(scan_err.fixture_polys) == 1
        assert scan_err.fixture_polys[0][0].bounds == pytest.approx((0.0, 0.0, 600.0, 500.0))

    def test_role_matches_thread_safety(self) -> None:
        errors: list[BaseException] = []

        def _worker(tid: int) -> None:
            try:
                m = DxfLayerMapping(walls=[f"T{tid}-WALL"])
                for step in range(200):
                    assert dxf_layers._role_matches(f"T{tid}-WALL", "walls", m) is True
                    assert dxf_layers._role_matches("A-WALL", "walls", m) is False
                    assert dxf_layers._role_matches("Τοίχοι", "walls", None) is True
                    if step % 40 == 0:
                        m.walls.append(f"T{tid}-W{step}")
                        assert dxf_layers._role_matches(f"T{tid}-W{step}", "walls", m) is True
            except BaseException as exc:  # pragma: no cover - error collector
                errors.append(exc)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not errors


# ===========================================================================
# P2-E3: Rectangles, Rafters, STRtree Ingest, Overlap Index & Plan Splitter
# ===========================================================================


class TestP2E3FastGeometryAndStrtree:
    def test_extract_axis_rectangles_parity_and_edge_cases(self) -> None:
        # Edge tolerances: negative, NaN, zero, +inf
        box_segs = [
            (0.0, 0.0, 800.0, 0.0),
            (0.0, 600.0, 800.0, 600.0),
            (0.0, 0.0, 0.0, 600.0),
            (800.0, 0.0, 800.0, 600.0),
        ]
        assert _extract_axis_rectangles(box_segs, tol_mm=-1.0) == []
        assert _extract_axis_rectangles(box_segs, tol_mm=float("nan")) == []
        assert _extract_axis_rectangles(box_segs, tol_mm=0.0) == _ref_extract_axis_rectangles(
            box_segs, tol_mm=0.0
        )
        assert _extract_axis_rectangles(
            box_segs, tol_mm=float("inf")
        ) == _ref_extract_axis_rectangles(box_segs, tol_mm=float("inf"))

        # Non-finite coordinates ignored safely without OverflowError / ValueError
        noisy = box_segs + [
            (0.0, float("nan"), 500.0, float("nan")),
            (0.0, 0.0, float("inf"), 0.0),
            (float("inf"), 0.0, float("inf"), 500.0),
        ]
        assert len(_extract_axis_rectangles(noisy)) == 1

        # Input caps: >250 horizontal segments returns []
        too_many = [(0.0, float(i * 10), 500.0, float(i * 10)) for i in range(251)] + [
            (0.0, 0.0, 0.0, 3000.0),
            (500.0, 0.0, 500.0, 3000.0),
        ]
        assert _extract_axis_rectangles(too_many) == []

        # Banker's rounding dedupe & lexicographic winner + 60-rect cap
        many_rects: list[tuple[float, float, float, float]] = []
        for idx in range(75):
            ox = float(idx * 1000)
            many_rects.extend(
                [
                    (ox, 0.0, ox + 500.0, 0.0),
                    (ox, 400.0, ox + 500.0, 400.0),
                    (ox, 0.0, ox, 400.0),
                    (ox + 500.0, 0.0, ox + 500.0, 400.0),
                ]
            )
        got_60 = _extract_axis_rectangles(many_rects)
        ref_60 = _ref_extract_axis_rectangles(many_rects)
        assert len(got_60) == 60
        assert got_60 == ref_60

        # Banker's half-to-even collision (-30/60 -> 0 vs 30/60 -> 0; 90/60 -> 2)
        banker = [
            (29.0, -29.0, 330.0, -29.0),
            (29.0, 300.0, 330.0, 300.0),
            (-29.0, 29.0, 270.0, 29.0),
            (-29.0, 329.0, 270.0, 329.0),
            (29.0, -29.0, 29.0, 329.0),
            (330.0, -29.0, 330.0, 329.0),
            (-29.0, -29.0, -29.0, 329.0),
            (270.0, -29.0, 270.0, 329.0),
        ]
        assert _extract_axis_rectangles(banker, tol_mm=45.0) == _ref_extract_axis_rectangles(
            banker, tol_mm=45.0
        )

        # Randomized parity + Cyprus CGRS93 / UTM 36N georeferenced coordinates
        rng = random.Random(2026)
        for base_x, base_y in (
            (0.0, 0.0),
            (200_000_000.0, 3_890_000_000.0),
            (530_000_000.0, 3_890_000_000.0),
        ):
            segs: list[tuple[float, float, float, float]] = []
            for _ in range(35):
                x0 = base_x + rng.uniform(0.0, 12_000.0)
                y0 = base_y + rng.uniform(0.0, 12_000.0)
                w = rng.uniform(200.0, 2200.0)
                h = rng.uniform(200.0, 1800.0)
                j1, j2 = rng.uniform(-44.0, 44.0), rng.uniform(-44.0, 44.0)
                segs.extend(
                    [
                        (x0, y0, x0 + w, y0 + rng.uniform(-10.0, 10.0)),
                        (x0 + j1, y0 + h, x0 + w + j2, y0 + h),
                        (x0 + j1 * 0.5, y0, x0 + j1 * 0.5, y0 + h),
                        (x0 + w + j2 * 0.5, y0, x0 + w + j2 * 0.5, y0 + h),
                    ]
                )
            assert _extract_axis_rectangles(segs, tol_mm=45.0) == _ref_extract_axis_rectangles(
                segs, tol_mm=45.0
            )

        # Huge span triggers bisect fallback (span / cell > 1e12) with exact parity
        huge_span = box_segs + [
            (1e15, 0.0, 1e15 + 800.0, 0.0),
            (1e15, 600.0, 1e15 + 800.0, 600.0),
            (1e15, 0.0, 1e15, 600.0),
            (1e15 + 800.0, 0.0, 1e15 + 800.0, 600.0),
        ]
        assert _extract_axis_rectangles(huge_span, tol_mm=45.0) == _ref_extract_axis_rectangles(
            huge_span, tol_mm=45.0
        )

    def test_strip_interior_pergola_rafters_asymmetric_ratio_twins_and_cgrs93(self) -> None:
        # 1. Asymmetric ratio boundary (ratio = 0.900009, 2 bins apart under log(1.10)!)
        ln0 = 1102.1
        ln_short = 991.9  # 991.9 / 1102.1 = 0.900009 >= 0.90; floor(log/log(1.10)) differs by 2!
        assert math.floor(math.log(ln0) / math.log(1.10)) - math.floor(
            math.log(ln_short) / math.log(1.10)
        ) == 2 or (ln_short / ln0 >= 0.90)
        asym_lines = [
            (Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=ln0, y_mm=0.0)),
            (Point2D(x_mm=0.0, y_mm=450.0), Point2D(x_mm=ln_short, y_mm=450.0)),
            (Point2D(x_mm=0.0, y_mm=900.0), Point2D(x_mm=ln_short, y_mm=900.0)),
            (Point2D(x_mm=0.0, y_mm=1350.0), Point2D(x_mm=ln0, y_mm=1350.0)),
        ]
        assert strip_interior_pergola_rafters(asym_lines) == _ref_strip_pergola(asym_lines)
        assert len(strip_interior_pergola_rafters(asym_lines)) == 2  # outer beams kept!

        # 2. Opposite-orientation segments MUST NOT be canonicalized (matches baseline/Rust)
        opp_lines = [
            (Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=0.0, y_mm=3000.0)),
            (Point2D(x_mm=450.0, y_mm=3000.0), Point2D(x_mm=450.0, y_mm=0.0)),
            (Point2D(x_mm=900.0, y_mm=0.0), Point2D(x_mm=900.0, y_mm=3000.0)),
            (Point2D(x_mm=1350.0, y_mm=3000.0), Point2D(x_mm=1350.0, y_mm=0.0)),
        ]
        assert strip_interior_pergola_rafters(opp_lines) == _ref_strip_pergola(opp_lines)
        assert len(strip_interior_pergola_rafters(opp_lines)) == 4

        # 3. Double-line joist twin collapse (<= 130 mm chaining from last element) + CGRS93
        bx, by = 200_000_000.0, 3_890_000_000.0
        twin_lines: list[tuple[Point2D, Point2D]] = []
        for k in range(5):
            y = by + k * 500.0
            twin_lines.append((Point2D(x_mm=bx, y_mm=y), Point2D(x_mm=bx + 3000.0, y_mm=y)))
            twin_lines.append(
                (Point2D(x_mm=bx, y_mm=y + 80.0), Point2D(x_mm=bx + 3000.0, y_mm=y + 80.0))
            )
            twin_lines.append(
                (Point2D(x_mm=bx, y_mm=y + 200.0), Point2D(x_mm=bx + 3000.0, y_mm=y + 200.0))
            )
        assert strip_interior_pergola_rafters(twin_lines) == _ref_strip_pergola(twin_lines)

        # 4. Duplicate identical lines (seen_seeds fast skip) + non-finite guard
        dups = [(Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=2000.0, y_mm=0.0))] * 200
        assert strip_interior_pergola_rafters(dups) is dups

        with_nan = asym_lines + [
            (Point2D(x_mm=float("nan"), y_mm=0.0), Point2D(x_mm=1000.0, y_mm=0.0))
        ]
        kept_nan = strip_interior_pergola_rafters(with_nan)
        assert len(kept_nan) == 3  # 2 outer beams + untouched NaN segment

        # 5. Huge t-span bisect fallback + randomized parity
        huge_t = asym_lines + [
            (Point2D(x_mm=1e15, y_mm=0.0), Point2D(x_mm=1e15 + 2000.0, y_mm=0.0))
        ]
        assert strip_interior_pergola_rafters(huge_t) == _ref_strip_pergola(huge_t)

        rng = random.Random(77)
        rand_lines: list[tuple[Point2D, Point2D]] = []
        for grp_i in range(6):
            ang = math.radians(grp_i * 29.0)
            ux, uy = math.cos(ang), math.sin(ang)
            nx, ny = -uy, ux
            ox, oy = rng.uniform(-5000, 5000), rng.uniform(-5000, 5000)
            for k in range(rng.randint(3, 7)):
                off = k * rng.uniform(320.0, 880.0)
                t_jit = rng.uniform(-120.0, 120.0)
                ln = 2000.0 * rng.uniform(0.88, 1.12)
                sx = ox + off * nx + t_jit * ux
                sy = oy + off * ny + t_jit * uy
                rand_lines.append(
                    (Point2D(x_mm=sx, y_mm=sy), Point2D(x_mm=sx + ln * ux, y_mm=sy + ln * uy))
                )
        rng.shuffle(rand_lines)
        assert strip_interior_pergola_rafters(rand_lines) == _ref_strip_pergola(rand_lines)

    def test_filter_non_room_polygons_live_keep_mask_and_empty_safety(self) -> None:
        # 1. Empty / NaN polygons must not crash with GEOSException
        r1 = shapely_box(0, 0, 4000, 4000)
        r2 = shapely_box(4000, 0, 8000, 4000)
        res_empty = filter_non_room_polygons([Polygon(), r1, r2])
        assert len(res_empty) == 3
        assert filter_non_room_polygons([Polygon(), Polygon()]) == [Polygon(), Polygon()]

        # 2. Hollow annular outer wrapper dropped while interior rooms kept
        outer_shell = shapely_box(-1000, -1000, 9000, 5000).difference(
            shapely_box(0, 0, 8000, 4000)
        )
        assert isinstance(outer_shell, Polygon)
        kept = filter_non_room_polygons([outer_shell, r1, r2])
        assert len(kept) == 2

        # 3. Pass 4 live keep_mask mutation: two isolated circular bubbles 200 mm apart
        #    Both stay kept (bubble 0 sees bubble 1 alive, then bubble 1 sees bubble 0 alive).
        #    Single isolated bubble far away -> DROPPED.
        b_iso = Point(30_000, 30_000).buffer(500.0, quad_segs=8)
        b_pair_0 = Point(20_000, 20_000).buffer(500.0, quad_segs=8)
        b_pair_1 = Point(21_200, 20_000).buffer(500.0, quad_segs=8)  # gap = 200 mm <= 400 mm
        kept_b = filter_non_room_polygons([r1, r2, b_iso, b_pair_0, b_pair_1])
        assert b_iso not in kept_b
        assert b_pair_0 in kept_b and b_pair_1 in kept_b

        # 4. Pass 2 live keep_mask mutation: banner 0 dropped because of titleblock header text;
        #    adjacent small cell 1 touching ONLY banner 0 (area >= 6 m²) is dropped because
        #    keep_mask[0] was already flipped to False in index order!
        big_tb_banner = shapely_box(0, -1000, 9000, -100)  # 8.1 m², h=0.9m, w=9m (>=8*h)
        small_tb_cell = shapely_box(0, -1900, 3000, -1100)  # 2.4 m², 100 mm below banner
        peer_tb_cell = shapely_box(3100, -1900, 6100, -1100)  # peer 100 mm away
        labels = [("DRAWING NO: E-101", Point(1000, -500), "A-TEXT")]
        room_a = shapely_box(0, 10_000, 4000, 14_000)
        room_b = shapely_box(4000, 10_000, 8000, 14_000)
        kept_tb = filter_non_room_polygons(
            [big_tb_banner, small_tb_cell, peer_tb_cell, room_a, room_b],
            text_labels=labels,
        )
        assert kept_tb == [room_a, room_b]

        # 5. Pass 3 diagonal-X void dropped, compact square lift shaft preserved
        void_box = shapely_box(10_000, 0, 13_000, 3_000)  # 9 m²
        lift_box = shapely_box(15_000, 0, 16_800, 1_800)  # 3.24 m², aspect 1.0 (< 4.5, < 2.0)
        diag_lines = [
            (Point2D(x_mm=10_000, y_mm=0), Point2D(x_mm=13_000, y_mm=3_000)),
            (Point2D(x_mm=10_000, y_mm=3_000), Point2D(x_mm=13_000, y_mm=0)),
            (Point2D(x_mm=15_000, y_mm=0), Point2D(x_mm=16_800, y_mm=1_800)),
            (Point2D(x_mm=15_000, y_mm=1_800), Point2D(x_mm=16_800, y_mm=0)),
        ]
        kept_v = filter_non_room_polygons([r1, void_box, lift_box], all_lines=diag_lines)
        assert void_box not in kept_v
        assert lift_box in kept_v

    def test_room_spatial_index_shapely_22_traps_and_tie_breaks(self) -> None:
        r0 = ("R0", shapely_box(0, 0, 2000, 2000))
        r1 = ("R1", shapely_box(1000, 0, 3000, 2000))  # overlaps R0 on [1000, 2000]
        r2 = ("R2", shapely_box(4000, 0, 6000, 2000))  # equidistant with R1 at x=3500
        r_empty = ("RE", Polygon())
        pairs = [r_empty, r0, r1, r2]
        idx = _RoomSpatialIndex(pairs)

        probes = [
            Point(1500, 1000),  # inside both R0 & R1 -> lowest index R0
            Point(0, 1000),  # touches R0 -> R0 even when fallback < 0 or NaN!
            Point(3500, 1000),  # equidistant 500 mm to R1 & R2 -> lowest index R1
            Point(3500, 2500),  # exact distance check
            Point(20_000, 20_000),
            Point(),  # empty point
            Point(float("nan"), 0.0),
            Point(float("nan"), float("nan")),
            Point(float("inf"), 0.0),
        ]
        for pt in probes:
            for cap in (-10.0, 0.0, 500.0, 499.999, float("nan"), float("inf")):
                got = _find_containing_room(pt, pairs, max_fallback_dist_mm=cap, room_index=idx)
                exp = _find_containing_room(pt, pairs, max_fallback_dist_mm=cap)
                assert got == exp, f"pt={pt} cap={cap}: got={got} exp={exp}"

        # Pass 1 explicitly succeeds even when max_fallback_dist_mm < 0 or NaN
        assert idx.find(Point(0, 1000), max_fallback_dist_mm=-5.0) == "R0"
        assert idx.find(Point(1500, 1000), max_fallback_dist_mm=float("nan")) == "R0"
        # Lowest-index equidistant tie-break (even when R2 comes before R1!)
        rev_pairs = [r2, r1]
        assert (
            _RoomSpatialIndex(rev_pairs).find(Point(3500, 1000), max_fallback_dist_mm=500.0) == "R2"
        )

        # Cyprus CGRS93 exact boundary distance
        bx, by = 200_000_000.0, 3_890_000_000.0
        geo_pairs = [("G1", shapely_box(bx, by, bx + 4000.0, by + 4000.0))]
        g_idx = _RoomSpatialIndex(geo_pairs)
        assert g_idx.find(Point(bx + 5500.0, by + 2000.0), max_fallback_dist_mm=1500.0) == "G1"
        assert g_idx.find(Point(bx + 5500.01, by + 2000.0), max_fallback_dist_mm=1500.0) is None

    def test_exceeds_overlap_ratio_prevents_double_counting_and_scales_past_64(self) -> None:
        base = shapely_box(-5000, -5000, -4000, -4000)
        ov_idx = dxf_rao._make_overlap_index(base)
        # Candidate is 1000 x 1000 = 1,000,000 area
        cand = shapely_box(0, 0, 1000, 1000)
        # Two overlapping extras that cover the EXACT SAME 150 x 1000 (15%) strip of `cand`:
        # naive sum = 30% >= 20% (WRONG!), exact union overlap = 15% < 20% (RIGHT!)
        ov_idx.add(shapely_box(-200, 0, 150, 1000))
        ov_idx.add(shapely_box(-100, 0, 150, 1000))
        assert dxf_rao._exceeds_overlap_ratio(cand, ov_idx, 0.20) is False
        assert dxf_rao._exceeds_overlap_ratio(cand, ov_idx, 0.15) is True

        # Add a third disjoint 100 x 1000 (10%) strip -> exact union overlap = 25% >= 20%
        ov_idx.add(shapely_box(900, 0, 1100, 1000))
        assert dxf_rao._exceeds_overlap_ratio(cand, ov_idx, 0.20) is True

        # Exercise lazy STRtree (>64 extras) + tail scan with randomized parity vs unary_union
        rng = random.Random(99)
        u_ref = base
        idx_big = dxf_rao._make_overlap_index(base)
        for k in range(120):
            x = rng.uniform(0, 6000)
            y = rng.uniform(0, 6000)
            p = shapely_box(x, y, x + rng.uniform(300, 900), y + rng.uniform(300, 900))
            got = dxf_rao._exceeds_overlap_ratio(p, idx_big, 0.25)
            exp = (p.intersection(u_ref).area / max(p.area, 1.0)) >= 0.25
            assert got is exp, f"step {k}: got={got} exp={exp}"
            if not got:
                idx_big.add(p)
                u_ref = unary_union([u_ref, p])

    def test_pergola_reuse_only_when_layer0_empty_and_deferred_underlay(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        calls = 0
        orig_strip = dxf_rao.strip_interior_pergola_rafters

        def _spy_strip(lines: Any, **kw: Any) -> Any:
            nonlocal calls
            calls += 1
            return orig_strip(lines, **kw)

        monkeypatch.setattr(dxf_rao, "strip_interior_pergola_rafters", _spy_strip)

        room_poly = shapely_box(0, 0, 5000, 5000)
        unmatched = [(Point2D(x_mm=100, y_mm=100), Point2D(x_mm=1000, y_mm=100))]
        cached_val = [(Point2D(x_mm=200, y_mm=200), Point2D(x_mm=900, y_mm=200))]

        def _blank_scan(**overrides: Any) -> dxf_scanner._DxfScanResult:
            defaults: dict[str, Any] = {
                "scale": 1.0,
                "room_raw_polys": [room_poly],
                "text_labels": [],
                "leader_arrows": [],
                "fixture_polys": [],
                "fixture_texts": [],
                "furniture_polys": [],
                "wall_lines": [],
                "layer0_lines": [],
                "unmatched_lines": unmatched,
                "door_arcs": [],
                "fallback_door_arcs": [],
                "door_leaves": [],
                "window_lines": [],
                "db_points": [],
                "block_signs": [],
                "symbol_lines": [],
                "symbol_arcs": [],
                "symbol_circles": [],
            }
            defaults.update(overrides)
            return dxf_scanner._DxfScanResult(**defaults)

        # 1. Empty layer0_lines with matching cache -> reused (0 strip calls)
        s_reuse = _blank_scan(_cached_cleaned_unmatched=(1, 0, cached_val))
        out1 = dxf_rao._build_arch_underlay_lines(s_reuse, [room_poly], [])
        assert calls == 0
        assert len(out1) == 1 and out1[0][0].x_mm == 200.0

        # 2. Non-empty layer0_lines -> MUST NOT reuse cache (calls strip fresh on unmatched only!)
        s_no_reuse = _blank_scan(
            layer0_lines=[(Point2D(x_mm=0, y_mm=0), Point2D(x_mm=500, y_mm=0))],
            _cached_cleaned_unmatched=(1, 0, cached_val),
        )
        out2 = dxf_rao._build_arch_underlay_lines(s_no_reuse, [room_poly], [])
        assert calls == 1
        assert len(out2) == 1 and out2[0][0].x_mm == 100.0

        # 3. Deferred: when stair_lines already fill max_segments, strip is NEVER called!
        stair_fill = [
            (Point2D(x_mm=100 + i * 50, y_mm=100), Point2D(x_mm=100 + i * 50, y_mm=900))
            for i in range(10)
        ]
        s_full = _blank_scan(stair_lines=stair_fill, _cached_cleaned_unmatched=None)
        calls = 0
        out3 = dxf_rao._build_arch_underlay_lines(s_full, [room_poly], [], max_segments=5)
        assert len(out3) == 5
        assert calls == 0

    def test_plan_splitter_build_clusters_negative_zero_nan_inf_and_cgrs93(self) -> None:
        p0 = shapely_box(0, 0, 2000, 2000)
        p_ov = shapely_box(1000, 0, 3000, 2000)  # overlaps p0 (dist == 0)
        p_touch = shapely_box(3000, 0, 5000, 2000)  # touches p_ov (dist == 0)
        p_exact = shapely_box(6800, 0, 8800, 2000)  # dist to p_touch == 1800.0
        p_far = shapely_box(10601, 0, 12601, 2000)  # dist to p_exact == 1801.0
        p_empty = Polygon()
        polys = [p0, p_ov, p_touch, p_exact, p_far, p_empty]
        rooms = [_make_dummy_room(f"R{i}", p) for i, p in enumerate(polys)]

        # Negative gap_mm: GEOS dwithin(-1.0) returns overlapping pairs; MUST return singletons!
        neg = _build_clusters(rooms, polys, gap_mm=-1.0)
        assert [c.room_indices for c in neg] == [[0], [1], [2], [3], [4], [5]]

        # NaN gap_mm -> all singletons
        nan_c = _build_clusters(rooms, polys, gap_mm=float("nan"))
        assert [c.room_indices for c in nan_c] == [[0], [1], [2], [3], [4], [5]]

        # 0.0 and -0.0 -> merges overlapping + touching only
        for z in (0.0, -0.0):
            zc = _build_clusters(rooms, polys, gap_mm=z)
            assert [c.room_indices for c in zc] == [[0, 1, 2], [3], [4], [5]]

        # Exact inclusive boundary 1800.0 includes p_exact (1800.0) but excludes p_far (1801.0)
        c1800 = _build_clusters(rooms, polys, gap_mm=1800.0)
        assert [c.room_indices for c in c1800] == [[0, 1, 2, 3], [4], [5]]

        # +inf merges all non-empty polygons, leaves empty Polygon() as singleton
        cinf = _build_clusters(rooms, polys, gap_mm=float("inf"))
        assert [c.room_indices for c in cinf] == [[0, 1, 2, 3, 4], [5]]

        # Empty input
        assert _build_clusters([], [], gap_mm=1800.0) == []

        # Cyprus CGRS93 georeferenced boundary parity
        bx, by = 200_000_000.0, 3_890_000_000.0
        g_polys = [
            shapely_box(bx, by, bx + 4000.0, by + 4000.0),
            shapely_box(bx + 5800.0, by, bx + 9800.0, by + 4000.0),  # exact 1800.0 mm gap
            shapely_box(bx + 11600.01, by, bx + 15600.01, by + 4000.0),  # 1800.01 mm gap
        ]
        g_rooms = [_make_dummy_room(f"G{i}", p) for i, p in enumerate(g_polys)]
        gc_res = _build_clusters(g_rooms, g_polys, gap_mm=1800.0)
        assert [c.room_indices for c in gc_res] == [[0, 1], [2]]

        # Ensure NaN-vertex polygon stays safe without crashing (and zero pytest warnings)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            p_nan = Polygon([(0, 0), (float("nan"), 0), (1000, 1000), (0, 0)])
        nan_polys = [p0, p_nan]
        nan_rooms = [_make_dummy_room("N0", p0), _make_dummy_room("N1", p_nan)]
        out_nan = _build_clusters(nan_rooms, nan_polys, gap_mm=1800.0)
        assert sum(len(c.room_indices) for c in out_nan) == 2


class TestM3cIteration2Regressions:
    """Strict append-only regression tests for Iteration 1 blocking defects (I1-B1..I1-B6)."""

    @pytest.mark.parametrize("chunk_size", [1, 7, 64, 262_144])
    def test_i1_b1_ansi936_trailing_blank_lines_and_unicode_breaks(
        self, tmp_path: Path, chunk_size: int
    ) -> None:
        gbk_bedroom = "卧室".encode("gb18030").decode("latin-1").encode("utf-8")
        gbk_zhong = "中".encode("gb18030").decode("latin-1").encode("utf-8")
        gbk_u2028 = "中\u2028".encode("gb18030").decode("latin-1").encode("utf-8")
        native_deg = "25°C".encode("gb18030")

        payloads = [
            b"9\n$DWGCODEPAGE\n3\nANSI_936\n0\nTEXT\n1\n" + gbk_bedroom + b"\n0\nEOF\n\n",
            b"0\nANSI_936\n1\n" + gbk_zhong + b"\n0\nEOF\n\n",
            b"0\r\nANSI_936\r\n1\r\n" + gbk_zhong + b"\r\n0\r\nEOF\r\n\r\n",
            "ANSI_936\n°\n\n\n".encode(),
            b"ANSI_936\n\xc2\xb0\n\xc2\x85",
            b"ANSI_936\n\xc2\x85",
            "ANSI_936\n°\u2028\n".encode(),
            "ANSI_936\n°\u2029\u2028".encode(),
            b"ANSI_936\n" + gbk_u2028,
            b"ANSI_936\n" + gbk_u2028 + b"\n\n",
            b"0\nAC1015\n9\n$DWGCODEPAGE\n3\nANSI_936\n1\n" + native_deg + b"\n0\nEOF\n\n",
            b"0\nANSI_936\n0\nTEXT\n1\n" + gbk_bedroom + b"\n\n",
        ]
        for idx, raw in enumerate(payloads):
            p = tmp_path / f"b1_{idx}_{chunk_size}.dxf"
            p.write_bytes(raw)
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=chunk_size)
            st = dxf_sanitize._DecodeState()
            got_lines = list(dxf_sanitize._iter_decoded_dxf_lines(p, pf, st, chunk_size=chunk_size))
            ref_text, ref_reenc = dxf_sanitize._decode_dxf_bytes(raw)
            assert got_lines == ref_text.splitlines(), f"idx={idx} cs={chunk_size}"
            assert st.reencoded is ref_reenc, f"reenc idx={idx} cs={chunk_size}"

        # Exact triple-newline preserves one inner blank line (drops only the single final "")
        p_nl3 = tmp_path / f"nl3_{chunk_size}.dxf"
        p_nl3.write_bytes("ANSI_936\n°\n\n\n".encode())
        st_nl3 = dxf_sanitize._DecodeState()
        pf_nl3 = dxf_sanitize._scan_dxf_preflight(p_nl3, chunk_size=chunk_size)
        assert list(
            dxf_sanitize._iter_decoded_dxf_lines(p_nl3, pf_nl3, st_nl3, chunk_size=chunk_size)
        ) == ["ANSI_936", "°", ""]

        # Direct _emit_gbk_repaired_lines on sole empty line matches "\n".join([""]).splitlines()
        st_empty = dxf_sanitize._DecodeState()
        assert list(dxf_sanitize._emit_gbk_repaired_lines(iter([("", b"\n")]), st_empty)) == []
        assert st_empty.reencoded is True

    def test_i1_b1_ansi936_sanitize_eof_full_r2000_and_extractor_dangling_zero(
        self, tmp_path: Path
    ) -> None:
        gbk_bedroom = "卧室".encode("gb18030").decode("latin-1").encode("utf-8")
        p_eof = tmp_path / "eof_blank.dxf"
        p_eof.write_bytes(
            b"9\n$DWGCODEPAGE\n3\nANSI_936\n0\nTEXT\n1\n" + gbk_bedroom + b"\n0\nEOF\n\n"
        )
        assert dxf_sanitize.sanitize_dxf_text_file(p_eof) is True
        assert p_eof.read_text(encoding="utf-8") == (
            "9\n$DWGCODEPAGE\n3\nANSI_936\n0\nTEXT\n1\n卧室\n0\nEOF\n"
        )

        # Truncated TEXT ending in \n\n must not append spurious \P
        gbk_cn = "中文".encode("gb18030").decode("latin-1").encode("utf-8")
        p_trunc = tmp_path / "trunc_text.dxf"
        p_trunc.write_bytes(b"0\nANSI_936\n0\nTEXT\n1\n" + gbk_cn + b"\n\n")
        assert dxf_sanitize.sanitize_dxf_text_file(p_trunc) is True
        assert "中文\\P" not in p_trunc.read_text(encoding="utf-8")

        # Full ezdxf R2000 DXF with ANSI_936 + double-encoded "客厅" + trailing blank line \n\n
        import io

        doc = ezdxf.new("R2000")
        doc.modelspace().add_text(
            "客厅".encode("gb18030").decode("latin-1"),
            dxfattribs={"layer": "A-TEXT"},
        )
        buf = io.StringIO()
        doc.write(buf)
        raw_r2000 = (
            buf.getvalue()
            .replace("ANSI_1252", "ANSI_936")
            .replace("\r\n", "\n")
            .rstrip("\n")
            .encode("utf-8")
            + b"\n\n"
        )
        assert b"ANSI_936" in raw_r2000[:16_384]
        p_r2000 = tmp_path / "r2000_ansi936.dxf"
        p_r2000.write_bytes(raw_r2000)
        assert dxf_sanitize.sanitize_dxf_text_file(p_r2000) is True
        cleaned_r2000 = p_r2000.read_bytes()
        assert "客厅".encode() in cleaned_r2000
        assert b"EOF\\P" not in cleaned_r2000
        assert cleaned_r2000.endswith(b"0\nEOF\n")

        # Extractor dangling 0\n\n must NOT pair with spurious "" to flush trailing VERTEX
        gbk_zhong = "中".encode("gb18030").decode("latin-1").encode("utf-8")
        p_ext = tmp_path / "dangling_zero.dxf"
        p_ext.write_bytes(
            b"0\nANSI_936\n0\nSECTION\n2\nENTITIES\n"
            b"0\nTEXT\n8\nA-TEXT\n10\n0\n20\n0\n1\n" + gbk_zhong + b"\n"
            b"0\nPOLYLINE\n8\nA-WALL\n"
            b"0\nVERTEX\n10\n0\n20\n0\n"
            b"0\nVERTEX\n10\n1000\n20\n1000\n"
            b"0\n\n"
        )
        ext_doc = dxf_sanitize.extract_clean_dxf_from_entities_section(p_ext)
        assert ext_doc is not None
        entities = [(e.dxftype(), e.dxf.layer) for e in ext_doc.modelspace()]
        assert entities == [("TEXT", "A-TEXT")]

    @pytest.mark.parametrize("chunk_size", [1, 2, 3, 7, 17, 64])
    def test_i1_b2_cr_stripped_ctrl_lf_coalescing_and_non_coalescing(
        self, tmp_path: Path, chunk_size: int
    ) -> None:
        gbk_zhong = "中".encode("gb18030").decode("latin-1").encode("utf-8")
        cases = [
            # Plain UTF-8 coalescing
            b"a\r\x00\nb\r\x0b\nc\r\x0b\x0b\nd\r\x1f\ne\n",
            b"a\r\x00\x0b\x1f\nb",
            b"\r\x00\n",
            b"a\r\x00\n",
            # ANSI_936 coalescing (double-encoded UTF-8 & native GB18030)
            b"0\nANSI_936\r\x00\n1\r\x0b\n" + gbk_zhong + b"\r\x1f\n0\nEOF\r\x00\n",
            b"0\nAC1015\n9\n$DWGCODEPAGE\n3\nANSI_936\r\x00\n1\r\x0b\n"
            + "25°C".encode("gb18030")
            + b"\r\x1f\n0\nEOF\n",
            # Mixed-mode (R2018 + invalid UTF-8 CP1253 bytes) coalescing
            b"AC1032\n0\r\x00\nTEXT\r\x0b\n1\r\x1f\n\xc1\xc2\xc3\r\x00\n0\nEOF\n",
            # Non-coalescing cases
            b"a\r\r\nb\n",
            b"a\r\x00\r\nb\n",
            b"a\r\x00\r\x00\nb\n",
            b"a\r\n\x00\nb\n",
            b"a\r\x00",
            b"a\r\x00\n\x00\nb\n",
            b"ANSI_936\n\xc3\xa9\r\x00\r\x00\nb\r\n\x00\nc\r\x00",
        ]
        for idx, raw in enumerate(cases):
            p = tmp_path / f"b2_{idx}_{chunk_size}.dxf"
            p.write_bytes(raw)
            pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=chunk_size)
            st = dxf_sanitize._DecodeState()
            got = list(dxf_sanitize._iter_decoded_dxf_lines(p, pf, st, chunk_size=chunk_size))
            ref_text, ref_reenc = dxf_sanitize._decode_dxf_bytes(raw)
            assert got == ref_text.splitlines(), f"idx={idx} cs={chunk_size}"
            assert st.reencoded is ref_reenc, f"reenc idx={idx} cs={chunk_size}"

        # ANSI_936 32,768-char window exact count with \r\x00\n (coalesced len == 2)
        hdr = b"ANSI_936\r\x00\n"  # cleaned len == 10
        for pad_len in (32_757, 32_758):
            raw = hdr + (b"a" * pad_len) + "°".encode()
            p_win = tmp_path / f"b2_win_{pad_len}_{chunk_size}.dxf"
            p_win.write_bytes(raw)
            pf_w = dxf_sanitize._scan_dxf_preflight(p_win, chunk_size=chunk_size)
            st_w = dxf_sanitize._DecodeState()
            got_w = list(
                dxf_sanitize._iter_decoded_dxf_lines(p_win, pf_w, st_w, chunk_size=chunk_size)
            )
            ref_t, ref_r = dxf_sanitize._decode_dxf_bytes(raw)
            assert got_w == ref_t.splitlines()
            assert st_w.reencoded is ref_r

    @pytest.mark.parametrize("ctrl", [b"\x00", b"\x0b", b"\x0b\x0b", b"\x1f"])
    def test_i1_b2_sanitize_and_extract_preserve_line_entity(
        self, tmp_path: Path, ctrl: bytes
    ) -> None:
        raw_utf8 = (
            b"0\r" + ctrl + b"\nSECTION\r\n2\r\nENTITIES\r\n"
            b"0\r" + ctrl + b"\nLINE\r\n8\r\nA-WALL\r\n"
            b"10\r\n0\r\n20\r\n0\r\n11\r\n1000\r\n21\r\n0\r\n"
            b"0\r\nENDSEC\r\n0\r\nEOF\r\n"
        )
        p_ext = tmp_path / f"ext_{ctrl.hex()}.dxf"
        p_ext.write_bytes(raw_utf8)
        doc = dxf_sanitize.extract_clean_dxf_from_entities_section(p_ext)
        assert doc is not None
        assert [(e.dxftype(), e.dxf.layer) for e in doc.modelspace()] == [("LINE", "A-WALL")]

        p_san = tmp_path / f"san_{ctrl.hex()}.dxf"
        p_san.write_bytes(raw_utf8)
        assert dxf_sanitize.sanitize_dxf_text_file(p_san) is False
        assert p_san.read_bytes() == raw_utf8

        # Mixed-mode (raw CP1253 invalid UTF-8) also preserves the LINE entity
        raw_mixed = (
            b"0\nSECTION\n2\nENTITIES\n"
            b"0\r" + ctrl + b"\nLINE\n8\nA-WALL\n"
            b"10\n0\n20\n0\n11\n1000\n21\n0\n"
            b"0\nTEXT\n8\nA-TEXT\n10\n0\n20\n0\n1\n\xc1\xc2\xc3\n"
            b"0\nENDSEC\n0\nEOF\n"
        )
        p_mix = tmp_path / f"mix_{ctrl.hex()}.dxf"
        p_mix.write_bytes(raw_mixed)
        doc_mix = dxf_sanitize.extract_clean_dxf_from_entities_section(p_mix)
        assert doc_mix is not None
        assert [e.dxftype() for e in doc_mix.modelspace()] == ["LINE", "TEXT"]
        assert dxf_sanitize.sanitize_dxf_text_file(p_mix) is True
        assert b"\\PLINE" not in p_mix.read_bytes()

    @pytest.mark.parametrize("chunk_size", [1, 7, 64, 262_144])
    @pytest.mark.parametrize(
        ("tail", "expect_reenc"),
        [
            (b"\n\x00", True),
            (b"\n\x01\x02", True),
            (b"\n\x0b", True),
            (b"\n\x1f", True),
            (b"\n\n\x00", True),
            (b"\x00", False),
        ],
    )
    def test_i1_b3_ansi936_trailing_control_bytes_reencoded_parity(
        self, tmp_path: Path, chunk_size: int, tail: bytes, expect_reenc: bool
    ) -> None:
        raw = b"0\nANSI_936\n1\n\xc3\xa9\n0\nEOF" + tail
        p = tmp_path / f"b3_{tail.hex()}_{chunk_size}.dxf"
        p.write_bytes(raw)
        pf = dxf_sanitize._scan_dxf_preflight(p, chunk_size=chunk_size)
        st = dxf_sanitize._DecodeState()
        got_lines = list(dxf_sanitize._iter_decoded_dxf_lines(p, pf, st, chunk_size=chunk_size))
        ref_text, ref_reenc = dxf_sanitize._decode_dxf_bytes(raw)
        assert got_lines == ref_text.splitlines()
        assert st.reencoded is ref_reenc is expect_reenc

        changed = dxf_sanitize.sanitize_dxf_text_file(p)
        assert changed is expect_reenc
        if expect_reenc:
            assert p.read_bytes() == b"0\nANSI_936\n1\n\xc3\xa9\n0\nEOF\n"
        else:
            assert p.read_bytes() == raw

    def test_i1_b4_midpoint_safe_and_extract_axis_rectangles_near_origin_exact_parity(self) -> None:
        from cyelec.ingest.arch_symbols import _midpoint_safe

        # Overflow, infinity, NaN, signed zero, subnormal, and near-origin exact hex parity
        assert _midpoint_safe(0.1, 0.5).hex() == ((0.1 + 0.5) * 0.5).hex() == "0x1.3333333333333p-2"
        assert _midpoint_safe(0.1, 0.5) == _midpoint_safe(0.5, 0.1)
        assert _midpoint_safe(1e308, 1e308) == 1e308
        assert _midpoint_safe(-1e308, -1e308) == -1e308
        assert math.isinf(_midpoint_safe(float("inf"), float("inf")))
        assert _midpoint_safe(float("inf"), float("inf")) > 0.0
        assert _midpoint_safe(float("-inf"), float("-inf")) == float("-inf")
        assert math.isnan(_midpoint_safe(float("inf"), float("-inf")))
        assert math.isnan(_midpoint_safe(float("nan"), 1.0))
        assert math.copysign(1.0, _midpoint_safe(-0.0, -0.0)) == -1.0
        tiny = math.nextafter(0.0, 1.0)
        assert _midpoint_safe(tiny, tiny * 3.0) == (tiny + tiny * 3.0) * 0.5

        rng = random.Random(2026)
        for _ in range(2_000):
            a = rng.uniform(0.0, 100.0)
            b = a + rng.uniform(-45.0, 45.0)
            assert _midpoint_safe(a, b) == (a + b) * 0.5
            assert _midpoint_safe(a, b) == _midpoint_safe(b, a)

        # Repro 1a: trivial (0.1, 0.5) hex parity
        segs_1a = [
            (0.1, 0.0, 500.1, 0.0),
            (0.5, 400.0, 500.5, 400.0),
            (0.3, 0.0, 0.3, 400.0),
            (500.3, 0.0, 500.3, 400.0),
        ]
        r_1a = _extract_axis_rectangles(segs_1a, tol_mm=45.0)
        assert r_1a == _ref_extract_axis_rectangles(segs_1a, tol_mm=45.0)
        assert r_1a[0].minx.hex() == "0x1.3333333333333p-2"

        # Repro 1b: banker's rounding round(lo_x / 60) dedupe-count at lo_x = 30.0 (len == 1)
        xa0, xb0 = 9.042600647030032, 50.95739935296997
        segs_1b = [
            (30.0, 0.0, 520.0, 0.0),
            (30.0, 400.0, 520.0, 400.0),
            (xa0, 1.0, 565.0, 1.0),
            (xb0, 401.0, 565.0, 401.0),
            (30.0, 0.0, 30.0, 401.0),
            (520.0, 0.0, 520.0, 401.0),
            (565.0, 0.0, 565.0, 401.0),
        ]
        r_1b = _extract_axis_rectangles(segs_1b, tol_mm=42.0)
        assert len(r_1b) == 1
        assert r_1b == _ref_extract_axis_rectangles(segs_1b, tol_mm=42.0)

        # Repro 1c: binary inclusion at tol_mm=45.0 (len == 1)
        segs_1c = [
            (12.63558594962175, 0.0, 512.6355859496217, 0.0),
            (37.668161744416594, 400.0, 537.6681617444166, 400.0),
            (-19.848126152980832, 0.0, -19.848126152980832, 400.0),
            (525.1518738470192, 0.0, 525.1518738470192, 400.0),
        ]
        r_1c = _extract_axis_rectangles(segs_1c, tol_mm=45.0)
        assert len(r_1c) == 1
        assert r_1c == _ref_extract_axis_rectangles(segs_1c, tol_mm=45.0)

    def test_i1_b5_exceeds_overlap_ratio_rotated_cgrs93_utm36n_and_origin_parity(self) -> None:
        from shapely.affinity import rotate

        # Repro 2a: FALSE-False at min_ratio=0.25 on Cyprus CGRS93 (2e8, 3.89e9)
        ox, oy = 200_000_000.0, 3_890_000_000.0
        ang_a, w_a = 54.136342454387936, 499.9999996870756
        cand_a = rotate(shapely_box(ox, oy, ox + 2000.0, oy + 2000.0), ang_a, origin=(ox, oy))
        h0_a = rotate(shapely_box(ox, oy, ox + w_a * 0.5, oy + 2000.0), ang_a, origin=(ox, oy))
        h1_a = rotate(
            shapely_box(ox + w_a * 0.5, oy, ox + w_a, oy + 2000.0), ang_a, origin=(ox, oy)
        )
        idx_a = dxf_rao._make_overlap_index(h0_a)
        idx_a.add(h1_a)
        exp_a = (
            cand_a.intersection(unary_union([h0_a, h1_a])).area / max(cand_a.area, 1.0)
        ) >= 0.25
        assert dxf_rao._exceeds_overlap_ratio(cand_a, idx_a, 0.25) is exp_a

        # Repro 2b: FALSE-True at min_ratio=0.25 on Cyprus CGRS93 (2e8, 3.89e9)
        ang_b, hi_b = 13.027136736996292, 499.99999989569193
        cand_b = rotate(shapely_box(ox, oy, ox + 2000.0, oy + 2000.0), ang_b, origin=(ox, oy))
        h0_b = rotate(shapely_box(ox, oy, ox + hi_b, oy + 2000.0), ang_b, origin=(ox, oy))
        h1_b = rotate(
            shapely_box(ox - 100.0, oy + 200.0, ox + hi_b - 50.0, oy + 1800.0),
            ang_b + 17.0,
            origin=(ox, oy),
        )
        idx_b = dxf_rao._make_overlap_index(h0_b)
        idx_b.add(h1_b)
        exp_b = (
            cand_b.intersection(unary_union([h0_b, h1_b])).area / max(cand_b.area, 1.0)
        ) >= 0.25
        assert dxf_rao._exceeds_overlap_ratio(cand_b, idx_b, 0.25) is exp_b

        # Repro 2c: FALSE-True at min_ratio=0.25 at origin (0, 0)
        ang_c, hi_c = 68.20574754870412, 500.00000000000006
        cand_c = rotate(shapely_box(0.0, 0.0, 2000.0, 2000.0), ang_c, origin=(0.0, 0.0))
        h0_c = rotate(shapely_box(0.0, 0.0, hi_c, 2000.0), ang_c, origin=(0.0, 0.0))
        h1_c = rotate(
            shapely_box(-100.0, 200.0, hi_c - 50.0, 1800.0), ang_c + 17.0, origin=(0.0, 0.0)
        )
        idx_c = dxf_rao._make_overlap_index(h0_c)
        idx_c.add(h1_c)
        exp_c = (
            cand_c.intersection(unary_union([h0_c, h1_c])).area / max(cand_c.area, 1.0)
        ) >= 0.25
        assert dxf_rao._exceeds_overlap_ratio(cand_c, idx_c, 0.25) is exp_c

        # Randomized rotated near-threshold sweep on UTM 36N (5.33e8, 3.885e9) & CGRS93
        rng = random.Random(36)
        for ux, uy in ((533_000_000.0, 3_885_000_000.0), (ox, oy)):
            for _ in range(40):
                ang = rng.uniform(1.0, 89.0)
                w_cand = rng.choice((600.0, 2000.0))
                w_hit = w_cand * 0.25 * (1.0 + rng.uniform(-1e-9, 1e-9))
                cand = rotate(shapely_box(ux, uy, ux + w_cand, uy + 2000.0), ang, origin=(ux, uy))
                h0 = rotate(
                    shapely_box(ux, uy, ux + w_hit * 0.5, uy + 2000.0),
                    ang,
                    origin=(ux, uy),
                )
                h1 = rotate(
                    shapely_box(ux + w_hit * 0.5, uy, ux + w_hit, uy + 2000.0),
                    ang,
                    origin=(ux, uy),
                )
                idx = dxf_rao._make_overlap_index(h0)
                idx.add(h1)
                exp = (cand.intersection(unary_union([h0, h1])).area / max(cand.area, 1.0)) >= 0.25
                assert dxf_rao._exceeds_overlap_ratio(cand, idx, 0.25) is exp

                h_ov = rotate(
                    shapely_box(ux - 80.0, uy + 150.0, ux + w_hit - 40.0, uy + 1850.0),
                    ang + 17.0,
                    origin=(ux, uy),
                )
                h_full = rotate(shapely_box(ux, uy, ux + w_hit, uy + 2000.0), ang, origin=(ux, uy))
                idx2 = dxf_rao._make_overlap_index(h_full)
                idx2.add(h_ov)
                exp2 = (
                    cand.intersection(unary_union([h_full, h_ov])).area / max(cand.area, 1.0)
                ) >= 0.25
                assert dxf_rao._exceeds_overlap_ratio(cand, idx2, 0.25) is exp2

    def test_i1_b6_overlap_index_strtree_and_strict_2bin_pergola(self) -> None:
        # 1. Force _IncrementalOverlapIndex past threshold (> 64 extras) so STRtree builds,
        #    then add unindexed tail polygons and query candidates spanning BOTH tree & tail.
        base = shapely_box(-2000.0, -2000.0, -1000.0, -1000.0)
        idx = dxf_rao._make_overlap_index(base)
        all_polys = [base]
        for i in range(70):
            x0 = float(i * 1500)
            p = shapely_box(x0, 0.0, x0 + 1000.0, 1000.0)
            idx.add(p)
            all_polys.append(p)
        # Trigger STRtree construction via query once len(extras) > 64
        probe_empty = shapely_box(0.0, 5000.0, 100.0, 5100.0)
        assert dxf_rao._exceeds_overlap_ratio(probe_empty, idx, 0.25) is False
        assert len(idx.extras) > 64 and idx._tree is not None
        built_size = idx._tree_size
        assert built_size == 70

        # Append 5 unindexed tail strips overlapping near extra #0 (stays below rebuild trigger)
        for j in range(5):
            tail_p = shapely_box(1000.0 + j * 40.0, 0.0, 1100.0 + j * 40.0, 1000.0)
            idx.add(tail_p)
            all_polys.append(tail_p)
        assert len(idx.extras) == 75
        u_ref = unary_union(all_polys)

        # Candidate spanning tree polygon #0 ([800, 1000]) AND unindexed tail ([1000, 1260])
        for x_lo, min_r in ((700.0, 0.25), (850.0, 0.40), (850.0, 0.45), (1200.0, 0.10)):
            cand = shapely_box(x_lo, 0.0, x_lo + 1000.0, 1000.0)
            got = dxf_rao._exceeds_overlap_ratio(cand, idx, min_r)
            exp = (cand.intersection(u_ref).area / max(cand.area, 1.0)) >= min_r
            assert got is exp
        # Confirm tail remained unindexed during mixed tree+tail query
        assert idx._tree is not None and idx._tree_size == built_size < len(idx.extras)

        # 2. Strict == 2 bin-diff under log(1.10) asymmetric pergola pair (no `or` fallback!)
        ln0 = (1.10**73) * 1.001
        ln_short = ln0 * 0.9001
        bin_diff = math.floor(math.log(ln0) / math.log(1.10)) - math.floor(
            math.log(ln_short) / math.log(1.10)
        )
        assert bin_diff == 2
        assert 0.90 <= (ln_short / ln0) <= 1.10
        asym_lines = [
            (Point2D(x_mm=0.0, y_mm=0.0), Point2D(x_mm=ln0, y_mm=0.0)),
            (Point2D(x_mm=0.0, y_mm=450.0), Point2D(x_mm=ln_short, y_mm=450.0)),
            (Point2D(x_mm=0.0, y_mm=900.0), Point2D(x_mm=ln_short, y_mm=900.0)),
            (Point2D(x_mm=0.0, y_mm=1350.0), Point2D(x_mm=ln0, y_mm=1350.0)),
        ]
        got_perg = strip_interior_pergola_rafters(asym_lines)
        assert got_perg == _ref_strip_pergola(asym_lines)
        assert len(got_perg) == 2


class TestM3cIteration3Regressions:
    """Strict append-only regression tests for Iteration 2 blocking defect DEFECT-M3C-C2-2b."""

    def test_i2_c2_2b_r1_cgrs93_both_wrong_false_true(self) -> None:
        from shapely.affinity import rotate, translate

        ox, oy = 200_000_000.0, 3_890_000_000.0
        ang, d = 233.1015863816106, 0.0015
        min_ratio = 0.20
        hw = 2000.0 * min_ratio * (1.0 - 1.5e-6)
        cand = rotate(shapely_box(ox, oy, ox + 2000.0, oy + 2000.0), ang, origin=(ox, oy))
        h0 = rotate(shapely_box(ox + d, oy, ox + hw + d, oy + 4000.0), ang, origin=(ox, oy))
        h1 = rotate(
            shapely_box(ox - 1000.0, oy + 100.0, ox + hw * 0.5, oy + 1900.0),
            ang + 15.0,
            origin=(ox, oy),
        )

        base_ratio = cand.intersection(unary_union([h0, h1])).area / max(cand.area, 1.0)
        cl = translate(cand, -ox, -oy)
        local_union = unary_union([translate(h0, -ox, -oy), translate(h1, -ox, -oy)])
        local_ratio = cl.intersection(local_union).area / max(cl.area, 1.0)
        assert base_ratio < min_ratio
        assert local_ratio < min_ratio

        idx_base = dxf_rao._make_overlap_index(h0)
        idx_base.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_base, min_ratio) is False

        idx_extras = dxf_rao._make_overlap_index(Polygon())
        idx_extras.add(h0)
        idx_extras.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_extras, min_ratio) is False

    def test_i2_c2_2b_r2_utm36n_both_wrong_false_true(self) -> None:
        from shapely.affinity import rotate, translate

        ox, oy = 533_000_000.0, 3_885_000_000.0
        ang, d = 278.1008823846725, 0.0015
        min_ratio = 0.20
        hw = 2000.0 * min_ratio * (1.0 - 1.5e-6)
        cand = rotate(shapely_box(ox, oy, ox + 2000.0, oy + 2000.0), ang, origin=(ox, oy))
        h0 = rotate(shapely_box(ox + d, oy, ox + hw + d, oy + 4000.0), ang, origin=(ox, oy))
        h1 = rotate(
            shapely_box(ox - 1000.0, oy + 100.0, ox + hw * 0.5, oy + 1900.0),
            ang + 15.0,
            origin=(ox, oy),
        )

        base_ratio = cand.intersection(unary_union([h0, h1])).area / max(cand.area, 1.0)
        cl = translate(cand, -ox, -oy)
        local_union = unary_union([translate(h0, -ox, -oy), translate(h1, -ox, -oy)])
        local_ratio = cl.intersection(local_union).area / max(cl.area, 1.0)
        assert base_ratio < min_ratio
        assert local_ratio < min_ratio

        idx_base = dxf_rao._make_overlap_index(h0)
        idx_base.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_base, min_ratio) is False

        idx_extras = dxf_rao._make_overlap_index(Polygon())
        idx_extras.add(h0)
        idx_extras.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_extras, min_ratio) is False

    def test_i2_c2_2b_r3_cgrs93_narrow_room_22x_eps_false_true(self) -> None:
        from shapely.affinity import rotate, translate

        ox, oy = 200_000_000.0, 3_890_000_000.0
        ang, d = 357.9755728060317, 0.0038
        min_ratio = 0.15
        hw = 600.0 * min_ratio * (1.0 - 2.0e-5)
        cand = rotate(shapely_box(ox, oy, ox + 600.0, oy + 2000.0), ang, origin=(ox, oy))
        h0 = rotate(shapely_box(ox + d, oy, ox + hw + d, oy + 2000.0), ang, origin=(ox, oy))
        h1 = rotate(
            shapely_box(ox - 1000.0, oy + 900.0, ox + 40.0, oy + 1100.0),
            ang + 15.0,
            origin=(ox, oy + 1000.0),
        )

        base_ratio = cand.intersection(unary_union([h0, h1])).area / max(cand.area, 1.0)
        cl = translate(cand, -ox, -oy)
        local_union = unary_union([translate(h0, -ox, -oy), translate(h1, -ox, -oy)])
        local_ratio = cl.intersection(local_union).area / max(cl.area, 1.0)
        assert base_ratio < min_ratio
        assert local_ratio < min_ratio

        idx_base = dxf_rao._make_overlap_index(h0)
        idx_base.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_base, min_ratio) is False

        idx_extras = dxf_rao._make_overlap_index(Polygon())
        idx_extras.add(h0)
        idx_extras.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_extras, min_ratio) is False

    def test_i2_c2_2b_r4_cgrs93_adjacent_false_false(self) -> None:
        from shapely.affinity import rotate

        ox, oy = 200_000_000.0, 3_890_000_000.0
        ang, da = 73.28089493921483, -1e-4
        min_ratio = 0.25
        tw = 2000.0 * min_ratio * (1.0 - 2e-6)
        cand = rotate(shapely_box(ox, oy, ox + 2000.0, oy + 2000.0), ang, origin=(ox, oy))
        h0 = rotate(shapely_box(ox, oy, ox + tw * 0.5, oy + 2000.0), ang, origin=(ox, oy))
        h1 = rotate(
            shapely_box(ox + tw * 0.5, oy, ox + tw, oy + 2000.0),
            ang + da,
            origin=(ox, oy),
        )

        base_ratio = cand.intersection(unary_union([h0, h1])).area / max(cand.area, 1.0)
        assert base_ratio >= min_ratio

        idx_base = dxf_rao._make_overlap_index(h0)
        idx_base.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_base, min_ratio) is True

        idx_extras = dxf_rao._make_overlap_index(Polygon())
        idx_extras.add(h0)
        idx_extras.add(h1)
        assert dxf_rao._exceeds_overlap_ratio(cand, idx_extras, min_ratio) is True
