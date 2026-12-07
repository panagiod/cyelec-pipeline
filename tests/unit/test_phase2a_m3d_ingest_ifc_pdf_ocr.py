"""M3d (Phase 2A 4/4) — IFC, vector PDF & raster OCR/CV ingest speedups (P2-E4, P2-E5, P2-E6).

Every optimisation is pinned against a verbatim reference copy of the pre-M3d scalar code so the
fast paths stay bit-for-bit identical (same geometry, same ordering, same rounding).
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from PIL import Image, ImageDraw
from scipy import ndimage
from shapely.geometry import MultiPoint, Polygon
from shapely.geometry import box as shapely_box
from shapely.ops import unary_union

from cyelec.ingest import blueprint_cv, ifc_geometry, ocr_blueprint, pdf_vector_ingest
from cyelec.models.building import Point2D

FIXTURE_IFC = Path(__file__).resolve().parents[1] / "fixtures" / "cad" / "cyprus_minimal_house.ifc"


# --------------------------------------------------------------------------------------------
# P2-E6: separable rectangle morphology
# --------------------------------------------------------------------------------------------


@pytest.mark.parametrize("seed", range(6))
def test_rect_opening_closing_bit_identical_to_scipy(seed: int) -> None:
    rng = np.random.default_rng(seed)
    for _ in range(60):
        h, w = (int(v) for v in rng.integers(3, 70, 2))
        img = rng.random((h, w)) < rng.uniform(0.1, 0.95)
        r, c = int(rng.integers(1, 15)), int(rng.integers(1, 15))
        st = np.ones((r, c), dtype=bool)
        assert np.array_equal(
            blueprint_cv._rect_opening(img, r, c), ndimage.binary_opening(img, structure=st)
        ), (h, w, r, c)
        assert np.array_equal(
            blueprint_cv._rect_closing(img, r, c), ndimage.binary_closing(img, structure=st)
        ), (h, w, r, c)


def test_rect_morphology_returns_bool_arrays() -> None:
    img = np.zeros((20, 20), dtype=bool)
    img[5:15, 5:15] = True
    for fn in (blueprint_cv._rect_opening, blueprint_cv._rect_closing):
        for r, c in ((3, 3), (1, 4), (4, 1)):
            out = fn(img, r, c)
            assert out.dtype == np.bool_
            assert out.shape == img.shape


# --------------------------------------------------------------------------------------------
# P2-E6: vectorized mask_to_orthogonal_polygon
# --------------------------------------------------------------------------------------------


def _ref_mask_to_orthogonal_polygon(
    mask: np.ndarray, *, step: int = 4
) -> list[tuple[float, float]]:
    """Verbatim pre-M3d scalar implementation."""
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return []
    x0, x1 = int(xs.min()), int(xs.max())
    y0, y1 = int(ys.min()), int(ys.max())
    rects = []
    for y in range(y0, y1 + 1, step):
        y_end = min(y + step, y1 + 1)
        band = mask[y:y_end, x0 : x1 + 1].any(axis=0)
        in_run = False
        rx0 = 0
        for idx, val in enumerate(band):
            if val and not in_run:
                rx0 = idx
                in_run = True
            elif not val and in_run:
                rects.append(shapely_box(x0 + rx0, y, x0 + idx, y_end))
                in_run = False
        if in_run:
            rects.append(shapely_box(x0 + rx0, y, x1 + 1, y_end))
    if not rects:
        return [
            (float(x0), float(y0)),
            (float(x1), float(y0)),
            (float(x1), float(y1)),
            (float(x0), float(y1)),
        ]
    geom = unary_union(rects)
    if geom.geom_type == "MultiPolygon":
        geom = max(geom.geoms, key=lambda g: g.area)
    simp = geom.simplify(10.0, preserve_topology=True)
    if simp.geom_type != "Polygon" or simp.is_empty:
        simp = geom.envelope
    coords = list(simp.exterior.coords)[:-1]
    if len(coords) > 48:
        simp = geom.simplify(18.0, preserve_topology=True)
        if simp.geom_type == "Polygon" and not simp.is_empty:
            coords = list(simp.exterior.coords)[:-1]
    return [(round(float(cx), 1), round(float(cy), 1)) for cx, cy in coords]


@pytest.mark.parametrize("seed", range(5))
def test_mask_to_orthogonal_polygon_matches_scalar_reference(seed: int) -> None:
    rng = np.random.default_rng(100 + seed)
    for _ in range(25):
        h, w = (int(v) for v in rng.integers(4, 160, 2))
        mask = np.zeros((h, w), dtype=bool)
        for _k in range(int(rng.integers(1, 6))):
            ya, xa = int(rng.integers(0, h)), int(rng.integers(0, w))
            mask[ya : ya + int(rng.integers(1, h)), xa : xa + int(rng.integers(1, w))] = True
        mask &= rng.random((h, w)) > rng.uniform(0.0, 0.3)
        for step in (1, 3, 4):
            assert blueprint_cv.mask_to_orthogonal_polygon(
                mask, step=step
            ) == _ref_mask_to_orthogonal_polygon(mask, step=step)


def test_mask_to_orthogonal_polygon_edges() -> None:
    assert blueprint_cv.mask_to_orthogonal_polygon(np.zeros((5, 5), dtype=bool)) == []
    full = np.ones((12, 9), dtype=bool)
    assert blueprint_cv.mask_to_orthogonal_polygon(full) == _ref_mask_to_orthogonal_polygon(full)
    as_int = full.astype(np.uint8)
    assert blueprint_cv.mask_to_orthogonal_polygon(as_int) == _ref_mask_to_orthogonal_polygon(full)


# --------------------------------------------------------------------------------------------
# P2-E6: chamber segmentation on a synthetic scanned floor plan
# --------------------------------------------------------------------------------------------


def _synthetic_plan(mm_per_px: float) -> np.ndarray:
    px_per_m = 1000.0 / mm_per_px
    w_px, h_px = int(14 * px_per_m) + 80, int(10 * px_per_m) + 80
    img = Image.new("L", (w_px, h_px), 255)
    d = ImageDraw.Draw(img)
    t = max(4, int(0.25 * px_per_m))
    ox, oy = 40, 40
    ex, ey = ox + int(12 * px_per_m), oy + int(8 * px_per_m)
    d.rectangle([ox, oy, ex, ey], outline=0, width=t)
    mid_x = ox + int(5 * px_per_m)
    d.rectangle([mid_x, oy, mid_x + t, ey], fill=0)
    mid_y = oy + int(4 * px_per_m)
    d.rectangle([mid_x, mid_y, ex, mid_y + t], fill=0)
    # tiny specks that must be dropped by the speck filter
    for k in range(10):
        d.point((ox + 30 + 7 * k, oy + 30), fill=0)
    return np.asarray(img, dtype=np.uint8)


def test_segmentation_matches_pre_m3d_reference_on_synthetic_plan() -> None:
    mm_per_px = 25.0
    gray = _synthetic_plan(mm_per_px)
    res = blueprint_cv.segment_blueprint_walls_and_chambers(gray, mm_per_px=mm_per_px)
    # Values captured from the pre-M3d (HEAD e72edeb/43560b4) implementation on this exact raster.
    assert [(c.cid, c.area_m2, c.box, c.texture) for c in res.chambers] == [
        (1, 35.74, (50, 50, 239, 350), "plain")
    ]
    assert res.measured_footprint_span_m == 7.5
    for ch in res.chambers:
        ys, xs = np.where(ch.mask)
        assert ch.box == (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()))
        assert ch.mask.shape == gray.shape
        assert ch.mask.dtype == np.bool_
        assert ch.touches_outer_perimeter is True
    # Isolated 1 px specks never survive the speck filter into the barrier mask.
    assert not res.barriers[70, 70:140].any()


def test_segmentation_blank_raster_short_circuits() -> None:
    gray = np.full((300, 300), 255, dtype=np.uint8)
    res = blueprint_cv.segment_blueprint_walls_and_chambers(gray, mm_per_px=20.0)
    assert res.chambers == []


# --------------------------------------------------------------------------------------------
# P2-E6: Tesseract stdin piping & configurable workers
# --------------------------------------------------------------------------------------------


def test_ocr_workers_env_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CYELEC_OCR_WORKERS", "3")
    assert ocr_blueprint._ocr_workers() == 3
    monkeypatch.setenv("CYELEC_OCR_WORKERS", "99")
    assert ocr_blueprint._ocr_workers() == 8
    monkeypatch.setenv("CYELEC_OCR_WORKERS", "0")
    assert ocr_blueprint._ocr_workers() == 1
    monkeypatch.setenv("CYELEC_OCR_WORKERS", "junk")
    assert 1 <= ocr_blueprint._ocr_workers() <= 2
    monkeypatch.delenv("CYELEC_OCR_WORKERS")
    assert 1 <= ocr_blueprint._ocr_workers() <= 2


def test_run_tesseract_pil_falls_back_to_tempfile_when_stdin_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def fake_stdin(img_bytes: bytes, **_kw: Any) -> str | None:
        assert img_bytes.startswith(b"P")  # PNM magic
        calls.append("stdin")
        return None

    def fake_file(path: Path, **_kw: Any) -> str:
        assert path.suffix == ".png" and path.exists()
        calls.append("file")
        return "level\tpage\n"

    monkeypatch.setattr(ocr_blueprint, "_run_tesseract_stdin", fake_stdin)
    monkeypatch.setattr(ocr_blueprint, "_run_tesseract", fake_file)
    out = ocr_blueprint._run_tesseract_pil(Image.new("L", (40, 20), 255))
    assert out == "level\tpage\n"
    assert calls == ["stdin", "file"]


def test_run_tesseract_pil_exotic_mode_uses_tempfile(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_a: Any, **_kw: Any) -> str | None:
        raise AssertionError("stdin path must not be used for RGBA")

    monkeypatch.setattr(ocr_blueprint, "_run_tesseract_stdin", boom)
    monkeypatch.setattr(ocr_blueprint, "_run_tesseract", lambda path, **_kw: "ok")
    assert ocr_blueprint._run_tesseract_pil(Image.new("RGBA", (10, 10))) == "ok"


def test_run_tesseract_stdin_missing_binary(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr_blueprint, "_tesseract_bin", lambda: None)
    assert ocr_blueprint._run_tesseract_stdin(b"P5\n1 1\n255\n\x00") is None


def test_run_tesseract_stdin_nonzero_exit_returns_none(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ocr_blueprint, "_tesseract_bin", lambda: "/bin/false")
    assert ocr_blueprint._run_tesseract_stdin(b"P5\n1 1\n255\n\x00") is None


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
@pytest.mark.parametrize("mode", ["L", "RGB"])
def test_stdin_ocr_output_identical_to_tempfile_png(mode: str, tmp_path: Path) -> None:
    img = Image.new(mode, (520, 140), "white")
    d = ImageDraw.Draw(img)
    d.text((20, 40), "KITCHEN 12.5 m2  BEDROOM", fill="black", font_size=36)
    buf_path = tmp_path / "ref.png"
    img.save(buf_path)
    ref = ocr_blueprint._run_tesseract(buf_path, psm="11", tsv=True)
    got = ocr_blueprint._run_tesseract_pil(img, psm="11", tsv=True)
    assert got == ref
    assert "KITCHEN" in got


# --------------------------------------------------------------------------------------------
# P2-E4: IFC footprint vectorization, iterator prefetch & streaming digest
# --------------------------------------------------------------------------------------------


def _ref_mesh_footprint(verts: Any, faces: Any) -> tuple[list[Point2D], float] | None:
    """Verbatim pre-M3d scalar implementation of ``extract_ifc_mesh_footprint_mm``."""
    n_verts = len(verts) // 3
    if n_verts < 3:
        return None
    pts3 = [
        (
            float(verts[3 * i]) * 1000.0,
            float(verts[3 * i + 1]) * 1000.0,
            float(verts[3 * i + 2]) * 1000.0,
        )
        for i in range(n_verts)
    ]
    xs = [p[0] for p in pts3]
    ys = [p[1] for p in pts3]
    zs = [p[2] for p in pts3]
    min_z, max_z = min(zs), max(zs)
    height_mm = max(2400.0, round(max_z - min_z, 1))
    bottom_tris: list[Polygon] = []
    all_tris: list[Polygon] = []
    if faces and len(faces) >= 3:
        for i in range(0, len(faces) - 2, 3):
            ia, ib, ic = int(faces[i]), int(faces[i + 1]), int(faces[i + 2])
            if ia >= n_verts or ib >= n_verts or ic >= n_verts:
                continue
            pa, pb, pc = pts3[ia], pts3[ib], pts3[ic]
            area2 = abs((pb[0] - pa[0]) * (pc[1] - pa[1]) - (pc[0] - pa[0]) * (pb[1] - pa[1]))
            if area2 < 200.0:
                continue
            tri = Polygon([(pa[0], pa[1]), (pb[0], pb[1]), (pc[0], pc[1])])
            if not tri.is_valid:
                continue
            if pa[2] <= min_z + 150.0 and pb[2] <= min_z + 150.0 and pc[2] <= min_z + 150.0:
                bottom_tris.append(tri)
            if len(all_tris) < 240:
                all_tris.append(tri)
    poly = ifc_geometry._safe_union_polygons(bottom_tris)
    if poly is None or poly.area < 400_000.0:
        if all_tris and len(all_tris) <= 240:
            poly = ifc_geometry._safe_union_polygons(all_tris)
        else:
            hull = MultiPoint([(p[0], p[1]) for p in pts3]).convex_hull
            poly = hull if isinstance(hull, Polygon) else None
    if poly is not None and poly.area >= 400_000.0:
        simp = poly.simplify(25.0, preserve_topology=True)
        if isinstance(simp, Polygon) and simp.is_valid and simp.area >= 400_000.0:
            poly = simp
        coords = list(poly.exterior.coords)[:-1]
        if len(coords) >= 3:
            return [
                Point2D(x_mm=round(float(x), 2), y_mm=round(float(y), 2)) for x, y in coords
            ], height_mm
    minx, maxx, miny, maxy = min(xs), max(xs), min(ys), max(ys)
    if (maxx - minx) * (maxy - miny) < 400_000.0:
        return None
    return (
        [
            Point2D(x_mm=round(minx, 2), y_mm=round(miny, 2)),
            Point2D(x_mm=round(maxx, 2), y_mm=round(miny, 2)),
            Point2D(x_mm=round(maxx, 2), y_mm=round(maxy, 2)),
            Point2D(x_mm=round(minx, 2), y_mm=round(maxy, 2)),
        ],
        height_mm,
    )


def _box_mesh(
    x0: float, y0: float, x1: float, y1: float, z1: float
) -> tuple[list[float], list[int]]:
    v = [
        (x0, y0, 0.0), (x1, y0, 0.0), (x1, y1, 0.0), (x0, y1, 0.0),
        (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1),
    ]  # fmt: skip
    f = [0, 1, 2, 0, 2, 3, 4, 5, 6, 4, 6, 7, 0, 1, 5, 0, 5, 4, 1, 2, 6, 1, 6, 5]
    return [c for p in v for c in p], f


@pytest.mark.parametrize("seed", range(4))
def test_mesh_footprint_vectorized_matches_reference(seed: int) -> None:
    rng = np.random.default_rng(seed)
    cases: list[tuple[Any, Any]] = []
    for _ in range(20):
        x0, y0 = (float(v) for v in rng.uniform(-50, 50, 2))
        w, h = (float(v) for v in rng.uniform(0.2, 9.0, 2))
        verts, faces = _box_mesh(x0, y0, x0 + w, y0 + h, float(rng.uniform(2.2, 3.4)))
        cases.append((verts, faces))
        cases.append((tuple(verts), tuple(faces)))
        # random triangle soup incl. degenerate, out-of-range & partial index triples
        nv = int(rng.integers(3, 40))
        soup_v = [float(c) for c in rng.uniform(-6, 6, nv * 3)]
        soup_f = [int(c) for c in rng.integers(0, nv + 3, int(rng.integers(0, 90)))]
        cases.append((soup_v, soup_f))
        cases.append((soup_v + [0.5], soup_f))  # trailing non-multiple-of-3 vertex component
    cases.append(([0.0] * 6, [0, 1, 2]))  # < 3 vertices
    cases.append(([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0, 0.0], []))  # no faces, tiny AABB
    for verts, faces in cases:
        assert ifc_geometry.extract_ifc_mesh_footprint_mm(verts, faces) == _ref_mesh_footprint(
            verts, faces
        )


def test_file_sha256_streaming_matches_read_bytes(tmp_path: Path) -> None:
    from cyelec.ingest.ifc_ingest import _file_sha256

    p = tmp_path / "blob.bin"
    p.write_bytes(np.random.default_rng(3).bytes(3 * 1024 * 1024 + 17))
    assert _file_sha256(p) == hashlib.sha256(p.read_bytes()).hexdigest()


def test_prefetch_skips_small_or_unsupported_inputs() -> None:
    from cyelec.ingest.ifc_ingest import _prefetch_ifc_meshes

    class NoIter:
        pass

    assert _prefetch_ifc_meshes(NoIter(), None, None, [object()] * 20) == {}

    class BadIter:
        def iterator(self, *_a: Any, **_kw: Any) -> Any:
            raise RuntimeError("boom")

    assert _prefetch_ifc_meshes(BadIter(), None, None, [object()] * 20) == {}
    assert _prefetch_ifc_meshes(BadIter(), None, None, [object()] * 3) == {}

    class EmptyIter:
        def iterator(self, *_a: Any, **_kw: Any) -> Any:
            class _It:
                def initialize(self) -> bool:
                    return False

            return _It()

    assert _prefetch_ifc_meshes(EmptyIter(), None, None, [object()] * 20) == {}


def test_ifc_geom_threads_env(monkeypatch: pytest.MonkeyPatch) -> None:
    from cyelec.ingest.ifc_ingest import _ifc_geom_threads

    monkeypatch.setenv("CYELEC_IFC_GEOM_THREADS", "4")
    assert _ifc_geom_threads() == 4
    monkeypatch.setenv("CYELEC_IFC_GEOM_THREADS", "x")
    assert 1 <= _ifc_geom_threads() <= 2


def test_ifc_iterator_meshes_identical_to_create_shape() -> None:
    ifcopenshell = pytest.importorskip("ifcopenshell")
    import ifcopenshell.geom as geom

    from cyelec.ingest.ifc_ingest import (
        _configure_ifc_geom_settings,
        _ifc_mesh,
        _prefetch_ifc_meshes,
    )

    f = ifcopenshell.open(str(FIXTURE_IFC))
    settings = _configure_ifc_geom_settings(geom)
    ents = list(f.by_type("IfcSpace")) + [t for t, _h in ifc_geometry.find_ifc_sanitary_entities(f)]
    cache = _prefetch_ifc_meshes(geom, settings, f, ents, min_entities=0)
    assert cache, "iterator produced no meshes"
    for e in ents:
        if int(e.id()) not in cache:
            continue
        shp = geom.create_shape(settings, e)
        assert cache[int(e.id())] == (tuple(shp.geometry.verts), tuple(shp.geometry.faces))
        assert _ifc_mesh(geom, settings, e, cache) == cache[int(e.id())]


def test_ingest_ifc_identical_with_and_without_prefetch(monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("ifcopenshell")
    from cyelec.ingest import ifc_ingest

    real = ifc_ingest._prefetch_ifc_meshes

    def forced(*a: Any, **_kw: Any) -> Any:
        return real(*a, min_entities=0)

    monkeypatch.setattr(ifc_ingest, "_prefetch_ifc_meshes", forced)
    fast_model, fast_flags = ifc_ingest.ingest_ifc(FIXTURE_IFC)
    monkeypatch.setattr(ifc_ingest, "_prefetch_ifc_meshes", lambda *a, **k: {})
    slow_model, slow_flags = ifc_ingest.ingest_ifc(FIXTURE_IFC)
    assert fast_model.model_dump_json() == slow_model.model_dump_json()
    assert [fl.model_dump_json() for fl in fast_flags] == [
        fl.model_dump_json() for fl in slow_flags
    ]
    assert fast_model.source_sha256 == hashlib.sha256(FIXTURE_IFC.read_bytes()).hexdigest()


# --------------------------------------------------------------------------------------------
# P2-E5: vector PDF candidate-scale segment build
# --------------------------------------------------------------------------------------------


def test_extract_at_scale_points_equal_validated_point2d(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake_cavities(all_segs_mm: Any, labels: Any, hints: Any, **_kw: Any) -> Any:
        captured["segs"] = all_segs_mm
        return [], [], "stub"

    monkeypatch.setattr(pdf_vector_ingest, "_extract_pdf_wall_cavities", fake_cavities)
    rng = np.random.default_rng(9)
    raw = [
        ((float(a), float(b)), (float(c), float(d)), float(lw))
        for a, b, c, d, lw in rng.uniform(0, 800, (300, 5))
    ]
    page_h = 842.0
    _p, _l, method, segs = pdf_vector_ingest._extract_at_scale(raw, [], page_h, 0, 100)
    assert method == "stub" and segs is captured["segs"]
    mm = (25.4 / 72.0) * 100.0
    for ((x0, y0), (x1, y1), lw), (p0, p1, lw2) in zip(raw, segs, strict=True):
        e0 = Point2D(x_mm=round(x0 * mm, 1), y_mm=round((page_h - y0) * mm, 1))
        e1 = Point2D(x_mm=round(x1 * mm, 1), y_mm=round((page_h - y1) * mm, 1))
        assert p0 == e0 and p1 == e1 and lw2 == lw
        assert hash(p0) == hash(e0)
        assert p0.model_dump() == e0.model_dump()
        assert type(p0.x_mm) is float and type(p0.y_mm) is float
